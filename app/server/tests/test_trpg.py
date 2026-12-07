"""單人跑團: dice, keeper tags, the sheet, pixiv markup and a game from start to roll."""
import json
import random
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import chat  # noqa: E402
import pixiv  # noqa: E402
import trpg  # noqa: E402
from chat_hub import ChatHub  # noqa: E402

SKILL = HERE.parents[2] / '.claude' / 'skills' / 'ai-story'
SCENARIO = '# 雨夜的山莊\n\n## 真相\n' + '管理員把客人關在地下室。' * 60


class Fixed:
    """Dice that come up as told."""

    def __init__(self, *values):
        self.values = list(values)

    def randint(self, low, high):
        return self.values.pop(0)

    def sample(self, items, count):
        return list(items)[:count]


class RuleTests(unittest.TestCase):
    def test_dice_expressions(self):
        rng = Fixed(2, 3, 4, 1)
        self.assertEqual(trpg.roll_dice('1d3', rng), 2)
        self.assertEqual(trpg.roll_dice('-2D6+1', rng), -8)
        self.assertEqual(trpg.roll_dice('1d4 - 2', rng), -1)
        self.assertEqual(trpg.roll_dice('-3'), -3)
        for bad in ('', 'd', '1d1', '99d6', 'abc', '1d6+'):
            with self.assertRaises(ValueError):
                trpg.roll_dice(bad)

    def test_verdicts(self):
        self.assertEqual(trpg.judge(3, 50), '大成功')
        self.assertEqual(trpg.judge(50, 50), '成功')
        self.assertEqual(trpg.judge(51, 50), '失敗')
        self.assertEqual(trpg.judge(97, 50), '大失敗')
        # A low die that still misses a tiny target is not a critical.
        self.assertEqual(trpg.judge(4, 1), '失敗')

    def test_skill_names_from_a_japanese_scenario_map_to_the_sheet(self):
        sheet = trpg.make_sheet('記者', '阿明')
        self.assertEqual(trpg.skill_target(sheet, '目星'), ('觀察', 65))
        self.assertEqual(trpg.skill_target(sheet, '〈図書館〉'), ('圖書館', 70))
        self.assertEqual(trpg.skill_target(sheet, 'DEX×5'), ('敏捷', 55))
        self.assertEqual(trpg.skill_target(sheet, 'アイデア'), ('靈感', 75))
        self.assertEqual(trpg.skill_target(sheet, '觀察', '99'), ('觀察', 65))
        # Not on the sheet: her number within reason, or a low default.
        self.assertEqual(trpg.skill_target(sheet, '釣魚', '95'), ('釣魚', 90))
        self.assertEqual(trpg.skill_target(sheet, '釣魚'), ('釣魚', 20))

    def test_every_occupation_makes_a_sheet_from_known_skills(self):
        known = {name for name, _, _ in trpg.SKILLS}
        for name, job in trpg.OCCUPATIONS.items():
            self.assertLessEqual(set(job['skills']), known, name)
            self.assertEqual(len(job['stats']), len(trpg.STATS), name)
            sheet = trpg.make_sheet(name, '')
            self.assertEqual((sheet['hp'], sheet['san']), (job['hp'], job['san']))
        self.assertEqual(trpg.skill_target(trpg.make_sheet('科學家', ''), '化学'), ('科學', 75))
        self.assertEqual(trpg.skill_target(trpg.make_sheet('普通人', ''), '物理学'), ('科學', 5))

    def test_keeper_tags_are_taken_out_of_what_she_says(self):
        text, tags, memo = trpg.directives(
            '[fear]\nドアが開いた。\n門開了。\n<roll skill="目星" bonus="-10"/>\n<memo>惡意 3 點</memo>\n<hp change="-1d3"/>')
        self.assertEqual(text, '[fear]\nドアが開いた。\n門開了。')
        self.assertEqual(tags, [('roll', {'skill': '目星', 'bonus': '-10'}), ('hp', {'change': '-1d3'})])
        self.assertEqual(memo, '惡意 3 點')

    def test_pixiv_markup_and_ids(self):
        self.assertEqual(pixiv.novel_id('https://www.pixiv.net/novel/show.php?id=7000053#3'), '7000053')
        self.assertEqual(pixiv.novel_id(' 7000053 '), '7000053')
        self.assertIsNone(pixiv.novel_id('https://example.com/'))
        cleaned = pixiv.clean('[chapter:玄関]\n[[rb:目星 > めぼし]]で調べる。[newpage][pixivimage:123]\n[[jumpuri:地図 > https://x.test/]]')
        self.assertIn('## 玄関', cleaned)
        self.assertIn('目星（めぼし）で調べる。', cleaned)
        self.assertIn('（這裡原本有一張圖，沒有取得）', cleaned)
        self.assertIn('地図', cleaned)
        self.assertNotIn('https://', cleaned)


class GameTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        shutil.copytree(SKILL, self.root / '.claude' / 'skills' / 'ai-story')
        with patch.object(chat, 'find_claude', return_value='claude.exe'):
            self.hub = ChatHub(self.root, {})
        self.game = self.hub.mode('trpg')
        self.prompts: list[str] = []
        self.replies: list[str] = []

        def run(text, fresh_retry=False):
            self.prompts.append(self.game._header() + text)
            self.game._say(self.replies.pop(0))
            with self.hub.cond:
                self.game.busy = False
                self.game._request_provider = None
            self.game._push({'type': 'busy', 'value': False})

        for name, value in (('_run', run), ('_write_scenario', lambda theme: SCENARIO)):
            patcher = patch.object(self.game, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def wait(self):
        for _ in range(200):
            if not self.game.busy:
                return
            time.sleep(0.01)
        self.fail('still busy')

    def start(self, reply):
        self.replies.append(reply)
        self.assertTrue(self.game.start({'source': 'original', 'occupation': '偵探', 'name': '阿明', 'theme': '山莊'})['ok'])
        self.wait()

    def test_no_game_until_one_is_started(self):
        self.assertIsNone(self.game.public())
        self.assertEqual(self.game.send('我推開門')['reason'], 'no-game')
        self.assertIn('還沒有開團', self.game.prompt)
        self.assertEqual(self.game.start({'source': 'original', 'occupation': '海盜'})['reason'], 'invalid')
        self.assertEqual(self.game.start({'source': 'pixiv', 'occupation': '偵探', 'novel': 'abc'})['reason'], 'invalid')

    def test_scenario_stays_out_of_what_the_player_sees(self):
        self.start('[smile]\nはじめるよ。\n要開始囉。\n<title>雨夜的山莊</title>\n<memo>真相：管理員</memo>')
        self.assertIn('管理員把客人關在地下室', self.game.prompt)
        public = json.dumps(self.game.public(), ensure_ascii=False)
        self.assertNotIn('管理員', public)
        self.assertEqual(self.game.public()['status'], 'playing')
        self.assertEqual(self.game.public()['sheet']['name'], '阿明')
        self.assertEqual(self.game.public()['title'], '雨夜的山莊')
        self.game.title = None
        self.assertIsNone(self.game.public()['title'])
        shown = json.dumps(self.hub.poll(0)['events'], ensure_ascii=False)
        self.assertNotIn('管理員', shown)
        self.assertIn('開團了', self.prompts[0])

    def test_roll_is_made_by_the_server_and_told_to_her(self):
        self.start('[worry]\n鍵がかかっている。\n門鎖著。\n<roll skill="鍵開け"/>\n<choices>甲|乙</choices>')
        self.assertEqual(self.game.public()['pending'], {'kind': 'skill', 'label': '開鎖', 'target': 40, 'bonus': 0})
        self.assertEqual(self.game.log[-1]['choices'], [])
        self.game.rng = Fixed(41)
        self.replies.append('[sad]\n開かなかった。\n打不開。')
        self.assertEqual(self.game.roll()['verdict'], '失敗')
        self.wait()
        self.assertIn('擲出 41：失敗', self.prompts[-1])
        self.assertIsNone(self.game.public()['pending'])
        self.assertIn('🎲 開鎖（40）→ 41　失敗', [e.get('text') for e in self.game.log])
        self.assertEqual(self.game.roll()['reason'], 'no-roll')

    def test_sanity_check_takes_the_loss_from_the_sheet(self):
        self.start('[fear]\n何かがいる。\n有什麼東西在。\n<sancheck loss="0/1d3"/>')
        self.game.rng = Fixed(99, 2)
        self.replies.append('[fear]\n息が止まる。\n你屏住了呼吸。')
        self.game.roll()
        self.wait()
        self.assertEqual(self.game.public()['sheet']['san'], 58)
        self.assertIn('SAN 60 → 58', self.prompts[-1])

    def test_direct_changes_are_rolled_and_reported_next_turn(self):
        self.start('[surprise]\n足を滑らせた。\n你腳一滑。\n<hp change="-1d3"/>')
        hp = self.game.public()['sheet']['hp']
        self.assertIn(hp, (9, 10, 11))
        self.replies.append('[neutral]\n立ち上がった。\n你站了起來。')
        self.assertTrue(self.game.send('我站起來')['ok'])
        self.wait()
        self.assertIn(f'現在 {hp}/12', self.prompts[-1])
        self.assertIn(f'HP {hp}/12', self.prompts[-1])

    def test_speaking_instead_of_rolling_voids_the_roll(self):
        self.start('[worry]\n鍵がかかっている。\n門鎖著。\n<roll skill="開鎖"/>')
        self.replies.append('[neutral]\nわかった。\n好。')
        self.assertTrue(self.game.send('等等，我先敲門')['ok'])
        self.wait()
        self.assertIn('判定作廢', self.prompts[-1])
        self.assertIsNone(self.game.public()['pending'])

    def test_ending_closes_the_game_and_a_new_one_archives_it(self):
        self.start('[smile]\nおしまい。\n結束了。\n<end outcome="生還"/>\n<roll skill="觀察"/>')
        self.assertEqual(self.game.public()['status'], 'ended')
        self.assertIsNone(self.game.public()['pending'])
        self.start('[smile]\nもう一度。\n再一次。')
        self.assertEqual(self.game.public()['status'], 'playing')
        self.assertEqual(len(list((self.game.dir / 'archive').glob('*.json'))), 1)
        self.assertTrue(self.game.reset()['ok'])
        self.assertIsNone(self.game.public())
        self.assertFalse(self.game.game_path.exists())

    def test_pixiv_scenario_carries_the_author_and_refuses_adult_works(self):
        work = {'id': '7000053', 'title': 'ある学校の階段の怪談', 'author': 'あぁ無情', 'summary': '改変自由',
                'tags': ['ソロ'], 'text': '【玄関】' + '扉には鍵がかかっている。' * 40, 'images': 1,
                'url': 'https://www.pixiv.net/novel/show.php?id=7000053'}
        self.replies.append('[smile]\nはじめるよ。\n要開始囉。')
        with patch.object(pixiv, 'fetch', return_value=work):
            self.assertTrue(self.game.start({'source': 'pixiv', 'occupation': '學生',
                                             'novel': 'https://www.pixiv.net/novel/show.php?id=7000053#3'})['ok'])
            self.wait()
        self.assertEqual(self.game.public()['credit'], {'author': 'あぁ無情', 'url': work['url']})
        self.assertEqual(self.game.public()['title'], 'ある学校の階段の怪談')
        self.assertIn('扉には鍵がかかっている', self.game.prompt)
        self.assertIn('改変自由', self.game.prompt)
        before = self.game.public()
        with patch.object(pixiv, 'fetch', side_effect=pixiv.PixivError('這篇是 R-18 作品，這裡只支援全年齡的劇本。')):
            with self.assertRaises(pixiv.PixivError):
                self.game.start({'source': 'pixiv', 'occupation': '學生', 'novel': '123456'})
        self.assertEqual(self.game.public(), before)

    def scout(self, word, page=1):
        return {'word': word, 'page': page, 'total': 3, 'items': [
            {'id': str(7000000 + n), 'title': f'シナリオ{n}', 'author': '作者', 'chars': chars, 'bookmarks': 100 * n,
             'tags': ['ソロ'], 'summary': '一人用', 'date': '', 'too_long': False, 'url': f'https://www.pixiv.net/novel/show.php?id={7000000 + n}'}
            for n, chars in ((1, 8000), (2, 12000), (3, 20000), (4, 500), (5, 9000))]}

    def recommend(self, *replies, again=False):
        with patch.object(pixiv, 'search', self.scout), patch.object(self.game, '_memory_complete', side_effect=list(replies)) as call:
            result = self.game.send(trpg.MORE) if again else self.game.recommend({'occupation': '普通人', 'name': '阿明'})
            self.assertTrue(result['ok'], result)
            self.wait()
        return call

    def test_she_offers_scenarios_and_a_pick_starts_the_game(self):
        said = '[smile]\n三つ選んできたよ。\n我挑了三本。\n\n[curious]\n一つ目は部屋から出る話。\n第一本是逃出房間的故事。\n\n二つ目は雪山の話。\n第二本是雪山的故事。\n\n[question]\nどれにする？\n要玩哪一本？'
        self.game.rng = random.Random(3)
        call = self.recommend('挑好了', f'{said}\n<picks>1|2</picks>')
        # The first answer had no picks: she was asked again with what was wrong.
        self.assertEqual(call.call_count, 2)
        self.assertIn('不合格式', call.call_args_list[1].args[1])
        listing = call.call_args_list[0].args[1]
        self.assertNotIn('7000004', json.dumps(self.game.picks, ensure_ascii=False))
        self.assertEqual(listing.count('作者：'), 4)
        offer = self.game.log[-1]
        self.assertEqual(len(offer['lines']), 4)
        self.assertEqual(len(offer['choices']), 3)
        self.assertEqual(offer['choices'][-1], trpg.MORE)
        self.assertIsNone(self.game.public())
        picked = self.game.picks['items'][0]
        self.assertEqual(self.game.options()['picks'][0]['id'], picked['id'])
        self.assertEqual(self.game.send('我想玩別的')['reason'], 'no-game')
        work = {'id': picked['id'], 'title': picked['title'], 'author': '作者', 'summary': '', 'tags': ['ソロ'],
                'text': '部屋の扉は閉ざされている。' * 40, 'images': 0, 'url': picked['url']}
        self.replies.append('[smile]\nはじめるよ。\n要開始囉。')
        with patch.object(pixiv, 'fetch', return_value=work) as fetch:
            self.assertTrue(self.game.send(picked['label'])['ok'])
            self.wait()
        fetch.assert_called_once_with(picked['id'])
        self.assertEqual(self.game.public()['sheet']['occupation'], '普通人')
        self.assertEqual(self.game.public()['sheet']['name'], '阿明')
        self.assertIsNone(self.game.picks)

    def test_another_handful_leaves_out_what_was_offered_and_falls_back_without_a_speech(self):
        self.recommend('[smile]\n選んだよ。\n挑好了。\n\nこれとこれ。\n這本和這本。\n\nそれからこれ。\n還有這本。\n\nどれにする？\n要哪一本？\n<picks>1|2|3</picks>')
        self.assertEqual(len(self.game.picks['seen']), 4)
        with patch.object(pixiv, 'search', self.scout):
            self.assertTrue(self.game.send(trpg.MORE)['ok'])
            self.wait()
        self.assertIn('找不到', self.game.log[-1]['text'])
        self.game.picks['seen'] = []
        call = self.recommend('亂寫', '還是亂寫', again=True)
        self.assertEqual(call.call_count, 2)
        offer = self.game.log[-1]
        self.assertEqual(offer['lines'], [])
        self.assertEqual(len(offer['choices']), 4)

    def test_played_scenarios_are_kept_and_can_be_played_again(self):
        self.start('[smile]\nはじめるよ。\n要開始囉。\n<title>雨夜的山莊</title>')
        kept = self.game.kept()
        self.assertEqual(len(kept), 1)
        ident = kept[0]['id']
        self.assertEqual((kept[0]['title'], kept[0]['plays'], kept[0]['finished'], kept[0]['current']), ('雨夜的山莊', 1, 0, True))
        self.assertEqual(self.game.public()['kept'], ident)
        # The shelf never carries the scenario itself.
        self.assertNotIn('管理員', json.dumps(self.game.options(), ensure_ascii=False))
        self.replies.append('[smile]\nおしまい。\n結束了。\n<end outcome="生還"/>')
        self.game.send('我離開山莊')
        self.wait()
        kept = self.game.kept()[0]
        self.assertEqual((kept['finished'], kept['last']['outcome'], kept['current']), (1, '生還', False))
        self.assertEqual(self.game.review(ident, 4.5, '結局很好')['stars'], 4.5)
        self.assertEqual(self.game.kept()[0]['review']['text'], '結局很好')
        self.assertIn('4.5 顆星', self.game.reviews_note())
        with self.assertRaises(ValueError):
            self.game.review(ident, 7, '')
        with self.assertRaises(KeyError):
            self.game.review('own-nothing', 3, '')
        # Played again: no new scenario is written, and it keeps the name she first gave it.
        self.replies.append('[smile]\nもう一度。\n再一次。\n<title>別的名字</title>')
        with patch.object(self.game, '_write_scenario', side_effect=AssertionError('rewritten')):
            self.assertTrue(self.game.start({'source': 'saved', 'scenario': ident, 'occupation': '醫生'})['ok'])
            self.wait()
        self.assertIn('管理員把客人關在地下室', self.game.prompt)
        self.assertEqual(self.game.public()['title'], '雨夜的山莊')
        self.assertEqual(self.game.public()['sheet']['occupation'], '醫生')
        self.assertEqual([(k['plays'], k['finished']) for k in self.game.kept()], [(2, 1)])
        self.assertEqual(self.game.start({'source': 'saved', 'scenario': '../x', 'occupation': '醫生'})['reason'], 'invalid')
        self.game.forget(ident)
        self.assertEqual(self.game.kept(), [])
        self.assertIsNone(self.game.public()['kept'])
        self.assertEqual(self.game.public()['status'], 'playing')

    def test_games_from_before_scenarios_were_kept_are_filled_in(self):
        self.start('[smile]\nおしまい。\n結束了。\n<title>雨夜的山莊</title>\n<end outcome="生還"/>')
        self.start('[smile]\nはじめるよ。\n要開始囉。\n<title>第二團</title>')
        shutil.rmtree(self.game.scenarios_dir)
        for path in (self.game.dir / 'archive').glob('*.json'):
            data = json.loads(path.read_text(encoding='utf-8'))
            data['game'].pop('kept', None)
            data['game']['created'] = '2026-11-12T10:00:00'
            path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        self.game.game.pop('kept', None)
        self.game._backfill()
        kept = {k['title']: k for k in self.game.kept()}
        self.assertEqual(set(kept), {'雨夜的山莊', '第二團'})
        self.assertEqual((kept['雨夜的山莊']['id'], kept['雨夜的山莊']['finished']), ('own-20261112-100000', 1))
        self.assertTrue(kept['第二團']['current'])

    def test_no_picking_over_a_game_in_progress(self):
        self.start('[smile]\nはじめるよ。\n要開始囉。')
        self.assertEqual(self.game.recommend({'occupation': '普通人'})['reason'], 'in-game')
        self.assertEqual(self.game.recommend({'occupation': '海盜'})['reason'], 'invalid')


if __name__ == '__main__':
    unittest.main()
