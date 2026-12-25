"""Talk-only durable notes, bounded silent consolidation and character-local editing."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import chat
from chat_hub import ChatHub
from provider_runner import ProviderRunner
from talk_memory import MAX_LENGTH, SECTIONS, TalkMemory
import test_characters

PROJECT = Path(__file__).resolve().parents[3]
NOTES = '\n\n'.join(f'## {section}\n' + ('使用者喜歡貓。' if i == 0 else '（暫無）')
                      for i, section in enumerate(SECTIONS))


class TalkMemoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        shutil.copytree(PROJECT / '.claude', self.root / '.claude')
        self.hub = self.make_hub('gpt')
        self.talk = self.hub.mode('talk')

    def make_hub(self, character):
        with patch('chat.find_claude', return_value='claude.exe'):
            return ChatHub(self.root, {'character_id': character, 'talk_model': 'memory-model',
                                     'stories_dir': self.root / 'characters' / character / 'stories'})

    def turn(self, mode=None):
        mode = mode or self.talk
        mode._push({'type': 'user', 'text': '我喜歡貓。'})
        mode._say('[smile]\n猫は好き？\n你喜歡狗嗎？\n<choices>喜歡狗|喜歡鳥</choices>')

    def wait_job(self):
        deadline = time.monotonic() + 3
        with self.hub.cond:
            while self.talk._memory_pending and time.monotonic() < deadline:
                self.hub.cond.wait(.01)
        self.assertFalse(self.talk._memory_pending)

    def test_reset_consolidates_before_deleting_history_and_preserves_only_own_notes(self):
        other = self.make_hub('claude').mode('talk')
        other.memory.save('別人的記憶')
        self.turn()
        self.talk.session_id = 'chat-session'
        self.talk._save_state()
        reset_done = threading.Event()
        seen = {}

        def generate(system, prompt, *_):
            # Runs in the background from a copy: the reset has already cleared the conversation.
            self.assertTrue(reset_done.wait(2))
            self.assertFalse((self.talk.dir / 'session.json').exists())
            seen['events'] = len(self.hub.events)
            self.assertIn('我喜歡貓', prompt)
            self.assertIn('你喜歡狗嗎', prompt)
            self.assertNotIn('猫は好き', prompt)
            self.assertNotIn('喜歡鳥', prompt)
            self.assertIn(time.strftime('%Y-%m-%d'), prompt)
            self.assertIn('親口說過', system)
            self.assertFalse(self.talk.busy)
            self.assertIsNone(self.talk.session_id)
            return NOTES

        with patch.object(self.talk, '_memory_complete', side_effect=generate) as complete:
            started = time.monotonic()
            self.assertEqual(self.talk.reset(), {'ok': True})
            self.assertLess(time.monotonic() - started, 1)
            reset_done.set()
            self.wait_job()
            self.assertEqual(complete.call_count, 1)
            self.assertEqual(len(self.hub.events), seen['events'])  # The job pushed nothing.
            self.talk.reset()  # A greeting alone never becomes new memories.
            self.wait_job()
            self.assertEqual(complete.call_count, 1)
        self.assertEqual(self.talk.memory.path, self.talk.dir / 'memory.md')
        self.assertEqual(self.talk.memory.read(), NOTES)
        self.assertEqual(other.memory.read(), '別人的記憶')
        self.assertIsNone(self.talk.session_id)
        self.assertFalse(any(e['type'] == 'user' for e in self.talk.log))

    def test_note_update_keeps_fingerprint_and_resume_and_new_session_reads_latest(self):
        self.talk.memory.save('舊記憶')
        self.assertIsNone(self.talk._begin())
        fingerprint = self.talk.provider_fingerprint
        self.assertIn('舊記憶', self.talk._prompt('你好'))
        self.talk.session_id = 'keep-session'
        self.talk.busy = False
        self.talk._request_provider = None
        self.talk.memory.save('新記憶')
        self.assertIsNone(self.talk._begin())
        self.assertEqual(self.talk.provider_fingerprint, fingerprint)
        self.assertEqual(self.talk.session_id, 'keep-session')
        self.assertIn('--resume', self.talk._command())
        # The resumed session gets the newer notes once, in the message, never in the system prompt.
        self.assertIn('新記憶', self.talk._prompt('繼續'))
        self.assertNotIn('舊記憶', self.talk._prompt('繼續'))
        self.assertNotIn('新記憶', self.talk._prompt('再一句'))
        self.assertNotIn('新記憶', self.talk.prompt)
        # What it was given survives a restart.
        self.talk.memory.save('明天的記憶')
        again = self.make_hub('gpt').mode('talk')
        self.assertIn('明天的記憶', again._prompt('早安'))
        self.assertNotIn('明天的記憶', again._prompt('再一句'))
        again.memory.save('')
        self.assertIn('已經清空', again._prompt('還在嗎'))
        self.talk.memory.save('新話題的記憶')
        self.talk.session_id = None
        self.assertIn('新話題的記憶', self.talk._prompt('新話題'))
        self.assertNotIn('更新了', self.talk._prompt('新話題'))

    def test_story_requests_carry_only_what_she_knows_of_the_user(self):
        story = self.hub.mode('story')
        self.assertNotIn('你記得的使用者', story._prompt('推薦一本'))
        self.talk.memory.save(NOTES.replace('（暫無）', 'OTHER_SECTION', 1))
        sent = story._prompt('推薦一本')
        self.assertIn('## 你記得的使用者', sent)
        self.assertIn('使用者喜歡貓。', sent)
        self.assertNotIn('OTHER_SECTION', sent)
        self.assertNotIn('喜歡貓', story.prompt)
        story.session_id = 'keep-session'
        self.assertNotIn('喜歡貓', story._prompt('再一本'))

    def test_story_requests_carry_her_picking_notes(self):
        from picking import Picking, MAX_LENGTH as PICKING_LENGTH, tidy
        story = self.hub.mode('story')
        notes = Picking(story.cfg.get('stories_dir', story.root / 'stories'))
        self.assertNotIn('選書心得', story._prompt('推薦一本'))
        notes.save('## 選書心得\n- 簡介讀到最後再決定（《某書》）')
        sent = story._prompt('推薦一本')
        self.assertIn('## 你的選書心得', sent)
        self.assertIn('- 簡介讀到最後再決定（《某書》）', sent)
        self.assertNotIn('簡介讀到最後', story.prompt)
        self.assertNotIn('選書心得', self.talk._prompt('聊聊'))
        # A resumed session gets them once when they change, and no section once they are cleared.
        story.session_id = 'keep-session'
        self.assertNotIn('簡介讀到最後', story._prompt('再一本'))
        notes.save('星數只當入口')  # typed by hand, without the heading or a bullet
        self.assertIn('- 星數只當入口', story._prompt('再一本'))
        notes.save('')
        self.assertNotIn('選書心得', story._prompt('再一本'))
        with self.assertRaises(ValueError):
            notes.save('字' * (PICKING_LENGTH + 1))
        self.assertEqual(tidy('- ' + '\n- '.join(f'第{n}條' for n in range(12))).count('\n- '), 8)
        with self.assertRaises(ValueError):
            tidy('沒有條列的一段話')
        self.talk.memory.save(NOTES.replace('使用者喜歡貓。', '使用者怕恐怖題材。'))
        self.assertIn('使用者怕恐怖題材。', story._prompt('換一批'))
        self.assertNotIn('怕恐怖', story._prompt('再一批'))

    def test_api_requests_attach_latest_notes_without_changing_base_prompt(self):
        provider = {'id': 'custom', 'kind': 'openai-compatible', 'name': '測試', 'model': 'test'}
        self.talk.memory.save('貓咪筆記')
        self.talk._push({'type': 'user', 'text': '你好'})
        with patch.object(ProviderRunner, 'complete', return_value='你好') as complete:
            self.talk._request_provider = provider
            self.talk._run_provider('你好', provider)
        self.assertIn('## 你記得的事', complete.call_args.args[0])
        self.assertIn('貓咪筆記', complete.call_args.args[0])
        self.assertNotIn('貓咪筆記', self.talk.prompt)
        self.assertFalse(self.talk.busy)

    def test_interval_runs_once_after_busy_release_and_restart_does_not_repeat(self):
        with patch.object(self.talk, '_memory_complete', return_value=NOTES) as complete:
            for _ in range(9):
                self.turn()
            self.talk._maybe_consolidate_memory()
            self.assertEqual(complete.call_count, 0)
            self.turn()
            self.talk.busy = True
            self.talk._maybe_consolidate_memory()
            self.assertEqual(complete.call_count, 0)
            self.talk.busy = False
            self.talk._maybe_consolidate_memory()
            self.wait_job()
            self.assertEqual(complete.call_count, 1)
            for _ in range(4):
                self.talk._maybe_consolidate_memory()
            self.wait_job()
            self.assertEqual(complete.call_count, 1)
            for _ in range(10):
                self.turn()
            self.talk._maybe_consolidate_memory()
            self.wait_job()
            self.assertEqual(complete.call_count, 2)
        again = self.make_hub('gpt').mode('talk')
        with patch.object(again, '_memory_complete') as complete:
            again._consolidate_memory()
            again.reset()
            complete.assert_not_called()

    def test_restart_writes_down_what_no_round_has_read(self):
        with patch.object(self.talk, '_memory_complete', return_value=NOTES) as complete:
            for _ in range(3):
                self.turn()
            self.talk._maybe_consolidate_memory()  # six messages: no 20-message round yet
            self.assertEqual(complete.call_count, 0)
        again = self.make_hub('gpt').mode('talk')
        with patch.object(again, '_memory_complete', return_value=NOTES) as complete:
            again.flush_memory()
            with self.hub.cond:
                self.hub.cond.wait_for(lambda: not again._memory_pending, timeout=3)
            self.assertEqual(complete.call_count, 1)
            self.assertIn('我喜歡貓', complete.call_args.args[1])
            self.assertEqual(again.memory.read(), NOTES)
            again.flush_memory()  # already written: nothing read twice
            self.assertEqual(complete.call_count, 1)
        fresh = self.make_hub('claude').mode('talk')
        with patch.object(fresh, '_memory_complete') as complete:
            fresh.flush_memory()  # a greeting alone never becomes new memories
            complete.assert_not_called()

    def age(self, seconds, mode=None):
        """Make everything said so far in the saved conversation `seconds` old."""
        path = (mode or self.talk).dir / 'history.json'
        then = time.localtime(time.time() - seconds)
        history = json.loads(path.read_text(encoding='utf-8'))
        for e in history:
            if 'memory_date' in e:
                e.update(memory_date=time.strftime('%Y-%m-%d', then), at=time.strftime('%H:%M', then))
        path.write_text(json.dumps(history, ensure_ascii=False), encoding='utf-8')

    def test_a_talk_reopened_within_two_hours_goes_on(self):
        self.turn()
        self.talk.session_id = 'chat-session'
        self.talk._save_state()
        self.age(chat.TALK_REST - 600)
        again = self.make_hub('gpt').mode('talk')
        self.assertEqual([e['type'] for e in again.log], ['hinata', 'user', 'hinata'])
        self.assertEqual(again.session_id, 'chat-session')
        self.assertFalse((again.dir / 'left.json').exists())

    def test_a_talk_left_for_hours_starts_anew_and_is_written_down_first(self):
        self.turn()
        self.talk.session_id = 'chat-session'
        self.talk._save_state()
        (self.talk.dir / 'images').mkdir()
        self.age(chat.TALK_REST + 600)
        hub = self.make_hub('gpt')
        again = hub.mode('talk')
        # Only her greeting for now; nothing of the old conversation reaches the player or her.
        self.assertEqual([e['type'] for e in again.log], ['hinata'])
        self.assertFalse(any(e.get('type') == 'user' for e in hub.events))
        self.assertIsNone(again.session_id)
        self.assertFalse((again.dir / 'session.json').exists())
        self.assertFalse((again.dir / 'images').exists())
        self.assertNotIn('我喜歡貓', (again.dir / 'history.json').read_text(encoding='utf-8'))
        with patch.object(again, '_memory_complete', return_value=NOTES) as complete:
            again.flush_memory()
            with hub.cond:
                hub.cond.wait_for(lambda: not again._memory_pending, timeout=3)
            self.assertEqual(complete.call_count, 1)
            self.assertIn('我喜歡貓', complete.call_args.args[1])
            self.assertEqual(again.memory.read(), NOTES)
            again.flush_memory()  # in the notes now: the copy goes, and is not read twice
            self.assertEqual(complete.call_count, 1)
            self.assertFalse((again.dir / 'left.json').exists())

    def test_a_talk_put_away_waits_for_a_startup_that_can_write_it_down(self):
        self.turn()
        self.age(chat.TALK_REST + 600)
        offline = self.make_hub('gpt').mode('talk')
        with patch.object(offline, '_memory_complete', side_effect=RuntimeError('offline')):
            offline.flush_memory()
            with self.hub.cond:
                self.hub.cond.wait_for(lambda: not offline._memory_pending, timeout=3)
        self.assertEqual(offline.memory.read(), '')
        # What is said in the new conversation is numbered after the one put away.
        self.turn(offline)
        later = self.make_hub('gpt').mode('talk')
        with patch.object(later, '_memory_complete', return_value=NOTES) as complete:
            later.flush_memory()
            with self.hub.cond:
                self.hub.cond.wait_for(lambda: not later._memory_pending, timeout=3)
            self.assertEqual(complete.call_count, 1)
            self.assertEqual(complete.call_args.args[1].count('我喜歡貓'), 2)
        self.assertEqual(later.memory.read(), NOTES)
        self.assertEqual([e['type'] for e in later.log], ['hinata', 'user', 'hinata'])

    def test_only_small_talk_starts_anew(self):
        story = self.hub.mode('story')
        story._push({'type': 'user', 'text': '想聽貓的故事'})
        story._push({'type': 'hinata', 'text': '好。'})
        self.age(chat.TALK_REST + 600, story)
        again = self.make_hub('gpt').mode('story')
        self.assertIn('user', [e['type'] for e in again.log])

    def test_real_reply_completion_schedules_for_claude_and_api(self):
        for api in (False, True):
            with self.subTest(api=api):
                mode = self.make_hub('api' if api else 'cli').mode('talk')
                for _ in range(9):
                    self.turn(mode)
                mode._push({'type': 'user', 'text': '最後一句'})
                mode.busy = True
                proc = Mock(returncode=0)
                proc.stdout = iter([json.dumps({'type': 'assistant', 'message': {'content': [
                    {'type': 'text', 'text': '我知道了。'}]}})])
                provider = {'id': 'test', 'kind': 'openai-compatible', 'name': 'API', 'model': 'test'}
                done = threading.Event()

                def generate(*_):
                    self.assertFalse(mode.busy)
                    self.assertEqual(mode.log[-1]['text'], '我知道了。')
                    done.set()
                    return NOTES

                with patch.object(mode, '_memory_complete', side_effect=generate), \
                     patch('chat.subprocess.Popen', return_value=proc), \
                     patch.object(ProviderRunner, 'complete', return_value='我知道了。'):
                    if api:
                        mode._request_provider = provider
                    mode._run('最後一句')
                    self.assertTrue(done.wait(2))
                    # Wait for the note commit, too, before removing the temporary fixture.
                    with mode._memory_lock:
                        self.assertEqual(mode.memory.read(), NOTES)

    def test_failures_and_bad_output_preserve_notes_and_never_interrupt_reset(self):
        for result in (RuntimeError('offline'), '', 'x' * (MAX_LENGTH + 1), '格式錯誤'):
            with self.subTest(result=str(result)[:30]):
                self.talk.memory.save('保留筆記')
                self.turn()
                kwargs = {'side_effect': result} if isinstance(result, Exception) else {'return_value': result}
                with patch.object(self.talk, '_memory_complete', **kwargs), patch('chat.log'):
                    self.assertEqual(self.talk.reset(), {'ok': True})
                    self.wait_job()
                self.assertEqual(self.talk.memory.read(), '保留筆記')
                self.assertFalse(self.talk.busy)
                self.assertFalse(any(e['type'] == 'error' for e in self.talk.log))

    def test_overlong_result_is_sent_back_once_to_be_shortened(self):
        self.turn()
        long = NOTES + '字' * MAX_LENGTH
        with patch.object(self.talk, '_memory_complete', side_effect=[long, NOTES]) as complete:
            self.talk.reset()
            self.wait_job()
        self.assertEqual(self.talk.memory.read(), NOTES)
        self.assertEqual(complete.call_count, 2)
        again = complete.call_args_list[1].args
        self.assertEqual(again[0], self.talk.memory.system)
        self.assertIn(long, again[1])
        self.assertIn('1000 字以內', again[1])
        self.assertIsNone(self.talk.memory.shorten(NOTES))

    def test_failed_background_batch_does_not_repeat_until_twenty_more_messages(self):
        for _ in range(10):
            self.turn()
        with patch.object(self.talk, '_memory_complete', return_value='') as complete:
            self.talk._maybe_consolidate_memory()
            self.wait_job()
            self.talk._maybe_consolidate_memory()
            self.wait_job()
            self.assertEqual(complete.call_count, 1)
            # Reset retries uncommitted user messages once before throwing history away.
            self.talk.reset()
            self.wait_job()
            self.assertEqual(complete.call_count, 2)

    def test_queued_periodic_job_rechecks_busy_and_completed_checkpoint(self):
        for _ in range(10):
            self.turn()
        with patch.object(self.talk, '_memory_complete', return_value=NOTES) as complete:
            self.talk.busy = True
            self.talk._consolidate_memory(periodic=True)
            complete.assert_not_called()
            self.talk.busy = False
            self.talk._consolidate_memory()  # A reset already handled the queued batch.
            self.talk._consolidate_memory(periodic=True)
            self.assertEqual(complete.call_count, 1)

    def test_background_failure_does_not_change_successful_chat_events_or_session(self):
        for _ in range(9):
            self.turn()
        self.talk._push({'type': 'user', 'text': '你好'})
        self.talk.session_id = 'keep-session'
        provider = {'id': 'custom', 'kind': 'openai-compatible', 'name': '測試', 'model': 'test'}
        cursor = len(self.hub.events)
        with patch.object(ProviderRunner, 'complete', return_value='有在聽喔。'), \
             patch.object(self.talk, '_memory_complete', side_effect=RuntimeError('offline')), \
             patch('chat.log'):
            self.talk.busy = True
            self.talk._request_provider = provider
            self.talk._run_provider('你好', provider)
            self.wait_job()
        self.assertEqual([e['type'] for e in self.hub.events[cursor:]], ['hinata', 'busy'])
        self.assertEqual(self.talk.log[-1]['text'], '有在聽喔。')
        self.assertEqual(self.talk.session_id, 'keep-session')
        self.assertFalse(self.talk.busy)
        self.assertEqual(self.talk.last_generation['provider_id'], 'custom')

    def test_timeout_does_not_allow_late_write_or_block_reset(self):
        self.turn()
        self.talk.memory.save('保留筆記')
        release, returned = threading.Event(), threading.Event()

        def slow(*_):
            release.wait(2)
            returned.set()
            return NOTES

        with patch.object(chat, 'MEMORY_TIMEOUT', .04), patch.object(self.talk, '_memory_complete', side_effect=slow):
            started = time.monotonic()
            self.assertEqual(self.talk.reset(), {'ok': True})
            self.assertLess(time.monotonic() - started, 1)
            self.wait_job()  # The job gives up at its deadline while the model is still running.
            release.set()
            self.assertTrue(returned.wait(1))
        self.assertEqual(self.talk.memory.read(), '保留筆記')
        self.assertFalse(self.talk.busy)

    def test_manual_clear_wins_over_background_result_and_dismisses_old_conversation(self):
        for _ in range(10):
            self.turn()
        entered, release = threading.Event(), threading.Event()

        def generate(*_):
            entered.set()
            release.wait(2)
            return NOTES

        with patch.object(self.talk, '_memory_complete', side_effect=generate):
            self.talk._maybe_consolidate_memory()
            self.assertTrue(entered.wait(1))
            self.talk.save_memory('')
            release.set()
            self.wait_job()
            self.talk.reset()
        self.assertEqual(self.talk.memory.read(), '')

    def test_claude_consolidation_is_isolated_toolless_and_uses_talk_model(self):
        self.turn()
        self.talk.session_id = 'do-not-resume'
        foreground = self.talk._proc = Mock()
        runner = self.talk._runner = Mock()
        proc = Mock(returncode=0)
        proc.poll.return_value = 0
        proc.communicate.return_value = (json.dumps({'result': NOTES}), '')
        with patch('chat.subprocess.Popen', return_value=proc) as spawn:
            self.talk._consolidate_memory()
        cmd = spawn.call_args.args[0]
        self.assertEqual(cmd[cmd.index('--tools') + 1], '')
        self.assertEqual(cmd[cmd.index('--model') + 1], 'memory-model')
        self.assertIn('--no-session-persistence', cmd)
        self.assertNotIn('--resume', cmd)
        self.assertEqual(self.talk.session_id, 'do-not-resume')
        self.assertIs(self.talk._proc, foreground)
        self.assertIs(self.talk._runner, runner)
        self.assertIsNone(self.talk.last_generation)

    def test_non_claude_consolidation_resolves_and_prepares_talk_provider(self):
        self.turn()
        provider = {'id': 'custom', 'kind': 'openai-compatible', 'name': '測試', 'model': 'fallback',
                    'talk_model': 'talk-selected'}
        with patch.object(self.hub.providers, 'resolve', return_value=provider) as resolve, \
             patch.object(self.hub.providers, 'problem', return_value=None), \
             patch.object(self.hub.providers, 'prepare', side_effect=lambda p: p) as prepare, \
             patch.object(ProviderRunner, 'complete', return_value=NOTES) as complete:
            self.talk._consolidate_memory()
        resolve.assert_called_once_with('gpt', 'talk')
        prepare.assert_called_once_with(provider)
        self.assertIn('我喜歡貓', complete.call_args.args[1])
        self.assertEqual(self.talk.memory.read(), NOTES)

    def test_story_keeps_only_what_was_asked_of_her_storytelling(self):
        from telling import Telling
        self.talk.memory.save('只有閒聊知道')
        story = self.hub.mode('story')
        self.assertIsInstance(story.memory, Telling)

        def said(text, reply='好。'):
            story._push({'type': 'user', 'text': text})
            story._push({'type': 'hinata', 'text': reply})
            story._maybe_consolidate_memory()
            with self.hub.cond:
                self.assertTrue(self.hub.cond.wait_for(lambda: not story._memory_pending, timeout=3))

        with patch.object(story, '_memory_complete', return_value='## 說書心得\n（暫無）') as complete:
            # Her buttons and the requests the player writes are not his own words.
            story._push({'type': 'hinata', 'text': '想聽哪一本？', 'choices': ['換一批'], 'books': [{'title': '沼男'}]})
            for text in ('我想聽《沼男》', '換一批', '我想聽之前記下的《沼男》 https://kakuyomu.jp/works/123',
                         '我聽完《沼男》(stories/a) 了，想繼續聽後續', '請重寫《沼男》(stories/a) 的第 2 段「小標」'):
                said(text)
            complete.assert_not_called()
            said('以後原文舉例的作品名都不要省略。', '好，之後都留著。')
            self.assertEqual(complete.call_count, 1)
            self.assertEqual(complete.call_args.args[0], story.memory.system)
            self.assertIn('不要省略', complete.call_args.args[1])
            self.assertIn('我想聽《沼男》', complete.call_args.args[1])  # what led up to it, as context
            self.assertFalse(story.memory.path.exists())  # nothing for every book: no notes yet
            said('換一批')
            self.assertEqual(complete.call_count, 1)  # and that stretch is not read again
            complete.return_value = '```\n1. 原文舉例提到的作品名照樣講出來，不省略\n```'
            said('請重寫《沼男》(stories/a) 的第 2 段「小標」\n想改的地方：你每次都把作品名省略')
            self.assertEqual(story.memory.read(), '## 說書心得\n- 原文舉例提到的作品名照樣講出來，不省略')
            # An empty rewrite never wipes what she already wrote down.
            complete.return_value = '## 說書心得\n（暫無）'
            said('這本的戰鬥可以短一點')
            self.assertEqual(complete.call_count, 3)
            self.assertEqual(len(story.memory.items()), 1)
            complete.return_value = '亂格式'
            said('對話多留一點')
            self.assertEqual(len(story.memory.items()), 1)
            # What no round has written down goes with a copy when the conversation is cleared.
            complete.return_value = '- 對話多留一點'
            story.reset()
            with self.hub.cond:
                self.assertTrue(self.hub.cond.wait_for(lambda: not story._memory_pending, timeout=3))
            self.assertEqual(story.memory.items(), ['對話多留一點'])
            story.reset()  # a greeting alone is nothing to read
            self.assertEqual(complete.call_count, 5)
        sent = story._prompt('繼續')
        self.assertIn('## 你的說書心得\n', sent)
        self.assertIn('- 對話多留一點', sent)
        self.assertNotIn('只有閒聊知道', sent)
        self.assertNotIn('對話多留一點', story.prompt)
        self.assertNotIn('說書心得', self.talk._prompt('聊聊'))
        # A resumed session gets the notes once more when they change.
        story.session_id = 'keep-session'
        self.assertNotIn('說書心得', story._prompt('再一本'))
        story.save_memory('旁白少一點')  # typed by hand
        self.assertIn('- 旁白少一點', story._prompt('再一本'))
        self.assertFalse((story.dir / 'memory.md').exists())
        self.assertEqual(self.talk.memory.read(), '只有閒聊知道')

    def test_store_validates_and_atomic_failure_keeps_previous_file(self):
        store = self.talk.memory
        store.save('原筆記')
        for invalid in (None, 'x' * 1501, 'bad\x00text'):
            with self.assertRaises(ValueError):
                store.save(invalid)
        with patch.object(Path, 'replace', side_effect=OSError('disk error')):
            with self.assertRaises(OSError):
                store.save('新筆記')
        self.assertEqual(store.read(), '原筆記')
        self.assertEqual(list(store.path.parent.glob('memory-*.tmp')), [])
        self.assertIs(store.lock, TalkMemory(store.path.parent.parent).lock)

    def test_invalid_metadata_or_external_note_cannot_break_startup(self):
        store = self.talk.memory
        for invalid in ('[]', '{"last_event": "broken", "last_attempt": -1}', 'not-json'):
            store.path.parent.mkdir(parents=True, exist_ok=True)
            store.state_path.write_text(invalid, encoding='utf-8')
            again = self.make_hub('gpt').mode('talk')
            self.assertEqual(again._memory_seq, 0)
        store.path.write_text('x' * 1501, encoding='utf-8')
        self.assertEqual(store.read(), '')


class MemoryApiTests(unittest.TestCase):
    # Reuse the isolated player fixture, without inheriting its unrelated tests.
    setUp = test_characters.CharacterTests.setUp

    def test_read_edit_clear_and_validation_are_character_local(self):
        path = '/c/gpt/api/talk-memory'
        self.assertEqual(self.client.get(path).json(), {'name': 'GPT', 'text': ''})
        self.assertEqual(self.client.put(path, json={'text': NOTES}).status_code, 200)
        self.assertEqual(self.client.get(path).json()['text'], NOTES)
        self.assertEqual(self.client.get('/c/claude/api/talk-memory').json()['text'], '')
        for value in (42, 'x' * 1501, 'bad\x00text'):
            self.assertEqual(self.client.put(path, json={'text': value}).status_code, 400)
        self.assertEqual(self.client.delete(path).status_code, 200)
        self.assertEqual(self.client.get(path).json()['text'], '')
        own = self.root / 'characters/gpt/stories/_talk/memory.md'
        self.assertTrue(own.is_file())
        self.assertFalse((self.root / 'characters/claude/stories/_talk/memory.md').exists())
