"""Seat detection, migration, cache and all three tables' admission gates."""
import json
from pathlib import Path
import random
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import HTTPException
import pixiv
from scenario_players import (BRIEF_RULE, RULE, briefing, read_players, classify, candidate, gate, public_entry,
                              stale, written_for, readings, say_names)
from trpg import TrpgChat


class PlayersTests(unittest.TestCase):
    def test_9163146_has_two_investigators_even_in_the_taiman_variant(self):
        result = read_players({'tags': ['タイマンCoCシナリオ', '2人用シナリオ'],
                               'summary': '推奨人数：2人（KPとのタイマンも可）'})
        self.assertEqual(result, {'min': 2, 'max': 2, 'secret': False, 'source': 'explicit'})
        self.assertEqual(read_players({'tags': ['タイマンCoCシナリオ', '2人用シナリオ']})['min'], 2)

    def test_explicit_ranges_and_full_width_digits_beat_tags(self):
        for statement in ('PL人数 １～２人', 'プレイ人数：1〜2人', '推奨人数：1-2人', 'PL1～2人', '1～2PL'):
            with self.subTest(statement=statement):
                p = read_players({'summary': statement, 'tags': ['4人用シナリオ']})
                self.assertEqual((p['min'], p['max']), (1, 2))
        for statement in ('PL２人', '２PL', '推奨人数：２人'):
            self.assertEqual(read_players({'text': statement, 'tags': ['ソロ']})['min'], 2)

    def test_solo_tags(self):
        for tag in ('ソロシナリオ', 'ソロ', 'KPレス', 'タイマンCoCシナリオ'):
            self.assertEqual(read_players({'tags': [tag]})['max'], 1)

    def test_a_scenario_that_says_it_has_no_secret_is_not_secret(self):
        for text in ('推奨人数：2人\n秘匿HO：なし', 'PL2人　秘匿なし・PvPなし', '2PL 非秘匿', '推奨人数：2人\nPvP要素はありません'):
            with self.subTest(text=text):
                self.assertFalse(read_players({'summary': text})['secret'])
        self.assertTrue(read_players({'summary': '推奨人数：2人\nPvPなし、秘匿HOあり'})['secret'])

    def test_the_keepers_hidden_dice_are_not_a_secret_between_players(self):
        for text in ('推奨人数 KPとのタイマン若しくは2PL。\n移動中に睦月さんの目星(70%)を3回秘匿で振る。',
                     '推奨人数：2人\nKPは秘匿ダイスで判定してください', '2PL\nこのロールは秘匿'):
            with self.subTest(text=text):
                p = read_players({'text': text})
                self.assertEqual((p['min'], p['max'], p['secret']), (2, 2, False))
        self.assertTrue(read_players({'text': '推奨人数：2人\n秘匿HOあり。KPは秘匿で振る'})['secret'])

    def test_a_briefing_keeps_only_the_tagged_parts(self):
        complete = Mock(return_value='好的。\n<common> 現代日本，推薦戰鬥技能。 </common>\n<pc n="1">被捲入的一方</pc>\n<pc n="2">收到信的一方</pc>')
        brief = briefing('劇本' * 20000, 2, complete)
        self.assertEqual((brief['common'], brief['seats'], brief['rule']), ('現代日本，推薦戰鬥技能。', ['被捲入的一方', '收到信的一方'], BRIEF_RULE))
        self.assertEqual(len(json.loads(complete.call_args.args[1])['劇本']), 30000)
        # One seat's role alone is no assignment; a single-seat table has none.
        self.assertEqual(briefing('x', 2, Mock(return_value='<common>甲</common><pc n="1">乙</pc>'))['seats'], [])
        self.assertEqual(briefing('x', 1, complete)['seats'], [])
        for bad in (Mock(return_value='沒有'), Mock(return_value='<common>  </common>'), Mock(side_effect=RuntimeError('x'))):
            self.assertIsNone(briefing('x', 2, bad))

    def test_secret_ho_and_pvp(self):
        for tags, text in [(['2人用シナリオ', '秘匿HO'], ''), (['2人用シナリオ', 'PvP'], ''),
                           ([], 'PL人数2人\nHO1 隠された目的\nHO2 秘密の目標')]:
            p = read_players({'tags': tags, 'text': text})
            self.assertTrue(p['secret'])
            with self.assertRaises(HTTPException):
                gate(p, 2)

    def test_undecided_uses_one_model_call_and_strict_retry(self):
        work = {'text': 'あ' * 7000, 'summary': '說明', 'tags': ['CoC']}
        complete = Mock(return_value='<players min="1" max="2" secret="no"/>')
        p = classify(work, complete)
        self.assertEqual((p['min'], p['max'], p['source']), (1, 2, 'model'))
        self.assertEqual(complete.call_count, 1)
        self.assertEqual(len(json.loads(complete.call_args.args[1])['text']), 6000)
        complete = Mock(side_effect=['前言<players min="2" max="2" secret="no"/>', '<players min="2" max="2" secret="no"/>'])
        self.assertEqual(classify(work, complete)['min'], 2)
        self.assertEqual(complete.call_count, 2)

    def test_failed_fallback_refuses_instead_of_guessing(self):
        for bad in ('unknown', '<players min="2" max="1" secret="no"/>', '<players min="1" max="1" secret="false"/>'):
            complete = Mock(return_value=bad)
            p = classify({}, complete)
            self.assertEqual(complete.call_count, 2)
            for seats in (1, 2):
                with self.assertRaises(HTTPException) as caught:
                    gate(p, seats)
                self.assertEqual(caught.exception.detail['code'], 'players_unknown')

    def test_range_can_seat_both_counts_and_secret_solo_is_allowed(self):
        p = {'min': 1, 'max': 2, 'secret': False, 'source': 'explicit'}
        gate(p, 1)
        gate(p, 2)
        gate({**written_for(1), 'secret': True}, 1)

    def test_candidates_drop_only_decided_mismatches_and_secrets(self):
        works = [{'tags': ['ソロ']}, {'tags': ['2人用シナリオ']}, {'tags': ['CoC']},
                 {'tags': ['2人用シナリオ', '秘匿HO']}]
        self.assertEqual([candidate(w, 1) for w in works], [True, False, True, False])
        self.assertEqual([candidate(w, 2) for w in works], [False, True, True, False])
        self.assertTrue(public_entry(works[1], 1)['disabled'])
        self.assertIn('三人跑團', public_entry(works[1], 1)['reason'])


class ReadingTests(unittest.TestCase):
    def test_a_name_left_in_the_scenarios_chinese_is_said_by_its_reading(self):
        names = readings('## 登場人物\n歐文·哈洛威（オーウェン・ハロウェイ）\n- 身分：學長（親切）')
        self.assertEqual(names, [('歐文·哈洛威', 'オーウェン・ハロウェイ'),
                                 ('哈洛威', 'ハロウェイ'), ('歐文', 'オーウェン')])
        lines = [{'ja': '歐文に背を向けます', 'zh': '背對歐文'}]
        say_names(lines, names)
        self.assertEqual(lines, [{'ja': 'オーウェンに背を向けます', 'zh': '背對歐文'}])


class SavedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.table = object.__new__(TrpgChat)
        self.table.dir = Path(self.temp.name)
        self.table.scenario_lock = threading.RLock()
        self.table._game_lock = threading.Lock()
        self.table.game = None
        self.table.rng = random.Random(0)
        self.table.hub = SimpleNamespace(providers=None, claude=None, character_id='claude')
        provider = patch('trpg.speak_once', side_effect=lambda *args, **kwargs: self.table._memory_complete(args[4], args[5]))
        provider.start()
        self.addCleanup(provider.stop)
        self.table._memory_complete = Mock(return_value='<players min="2" max="2" secret="no"/>')

    def test_saved_migration_runs_once_and_never_counts_a_refused_play(self):
        record = {'id': 'own-old', 'text': '未標人數的劇本', 'source': 'original', 'plays': 3}
        self.table._write_record(record)
        rows = self.table.kept(1)
        self.assertTrue(rows[0]['disabled'])
        self.assertEqual(self.table._memory_complete.call_count, 1)
        self.table.kept(2)
        with self.assertRaises(HTTPException):
            self.table.acquire('saved', record['id'], 1)
        self.assertEqual(self.table._memory_complete.call_count, 1)
        self.assertEqual(self.table._record(record['id'])['plays'], 3)

    def test_solo_start_gates_before_wiping_or_creating_a_game(self):
        self.table._write_record({'id': 'own-two', 'source': 'original', 'text': '劇本', 'players': written_for(2)})
        with self.assertRaises(HTTPException) as caught:
            self.table.start({'source': 'saved', 'scenario': 'own-two', 'occupation': '醫生'})
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIsNone(self.table.game)
        self.assertNotIn('plays', self.table._record('own-two'))

    def test_refused_fetch_is_cached_and_two_seat_table_reuses_it(self):
        work = {'id': '9163146', 'text': '原文' * 300, 'summary': '推奨人数：2人（KPとのタイマンも可）',
                'tags': ['タイマンCoCシナリオ', '2人用シナリオ'], 'title': '作品', 'author': '作者', 'url': 'u'}
        with patch.object(pixiv, 'fetch', return_value=work) as fetch:
            with self.assertRaises(HTTPException):
                self.table.acquire('pixiv', '9163146', 1)
            record = self.table.acquire('pixiv', '9163146', 2)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(record['plays'], 0)
        self.assertIsNone(self.table.game)

    def test_candidate_pool_is_filtered_before_the_model_gets_it(self):
        def search(word, page):
            return {'items': [dict(id=str(n), chars=5000, bookmarks=n, tags=[tag])
                              for n, tag in enumerate(('ソロ', '2人用シナリオ', 'CoC', '秘匿HO'))]}
        with patch.object(pixiv, 'search', search):
            self.assertEqual({w['id'] for w in self.table._candidates(set(), 1)}, {'0', '2', '3'})
            self.assertEqual({w['id'] for w in self.table._candidates(set(), 2)}, {'1', '2'})

    def test_failed_legacy_classification_is_disabled_and_not_retried_on_listing(self):
        self.table._memory_complete.return_value = '不知道'
        self.table._write_record({'id': 'own-unknown', 'source': 'original', 'text': '未標人數的劇本'})
        rows = self.table.kept(2)
        self.assertTrue(rows[0]['disabled'])
        self.assertIn('看不出這份劇本', rows[0]['reason'])
        self.assertEqual(self.table._memory_complete.call_count, 2)
        self.table.kept(1)
        self.assertEqual(self.table._memory_complete.call_count, 2)

    def test_undecided_result_from_an_older_rule_is_judged_once_more(self):
        old = {'min': None, 'max': None, 'secret': False, 'source': 'unknown'}
        self.table._write_record({'id': 'pixiv-1', 'source': 'pixiv', 'text': '探索者たちは廃校に集まった。', 'players': old})
        self.table._memory_complete.return_value = '<players min="1" max="4" secret="no"/>'
        record = self.table.acquire('saved', 'pixiv-1', 1)
        self.assertEqual((record['players']['min'], record['players']['max'], record['players']['source']), (1, 4, 'model'))
        self.table.acquire('saved', 'pixiv-1', 2)
        self.assertEqual(self.table._memory_complete.call_count, 1)

    def test_a_secret_refusal_from_an_older_rule_is_read_once_more(self):
        old = {'min': 2, 'max': 2, 'secret': True, 'source': 'explicit'}
        self.table._write_record({'id': 'pixiv-2', 'source': 'pixiv', 'text': '2PL\n目星を秘匿で振る。', 'players': old})
        self.assertFalse(self.table.acquire('saved', 'pixiv-2', 2)['players']['secret'])
        # One that is still secret is marked with the rule, and not read again.
        self.table._write_record({'id': 'pixiv-3', 'source': 'pixiv', 'text': '2PL\n秘匿HOあり', 'players': old})
        with self.assertRaises(HTTPException):
            self.table.acquire('saved', 'pixiv-3', 2)
        self.assertEqual(self.table._record('pixiv-3')['players']['rule'], RULE)
        self.assertFalse(stale(self.table._record('pixiv-3')['players']))
        self.table._memory_complete.assert_not_called()


if __name__ == '__main__':
    unittest.main()
