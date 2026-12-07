"""CPU tests for pictures shown to her in 閒聊 and 讀後討論. Run with unittest discover -s app/server/tests."""
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import chat  # noqa: E402
import chat_images  # noqa: E402
import test_characters  # noqa: E402
from chat_hub import ChatHub  # noqa: E402
from provider_runner import ProviderRunner  # noqa: E402
from providers import ProviderSettings  # noqa: E402

SKILL = HERE.parents[1] / '.claude' / 'skills' / 'ai-story'
REPLY = '[smile]\nきれいな絵ね。\n好漂亮的畫。'


def picture(size=(40, 30), mode='RGB', kind='PNG') -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, (200, 120, 40, 128)[:len(mode)]).save(out, kind)
    return out.getvalue()


def claude_proc(session='s1'):
    proc = Mock()
    proc.returncode = 0
    proc.stdout = iter([json.dumps({'type': 'system', 'subtype': 'init', 'session_id': session}),
                        json.dumps({'type': 'assistant', 'message': {'model': 'test', 'content': [
                            {'type': 'text', 'text': REPLY}]}}),
                        json.dumps({'type': 'result', 'is_error': False})])
    return proc


class NormalizeTests(unittest.TestCase):
    def test_pictures_are_shrunk_and_saved_as_jpeg_or_png(self):
        body, ext = chat_images.normalize(picture((4000, 1000), kind='JPEG'))
        self.assertEqual(ext, '.jpg')
        self.assertEqual(Image.open(io.BytesIO(body)).size, (chat_images.MAX_EDGE, chat_images.MAX_EDGE // 4))
        body, ext = chat_images.normalize(picture(mode='RGBA'))
        self.assertEqual(ext, '.png')
        self.assertEqual(Image.open(io.BytesIO(body)).mode, 'RGBA')
        self.assertEqual(chat_images.normalize(picture(kind='GIF'))[1], '.jpg')
        self.assertEqual(chat_images.normalize(picture(kind='WEBP'))[1], '.jpg')

    def test_other_files_and_oversized_uploads_are_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'images'
            self.assertEqual(chat_images.save(folder, b'<svg onload="x"></svg>', set())['reason'], 'not-image')
            self.assertEqual(chat_images.save(folder, b'x' * (chat_images.MAX_UPLOAD + 1), set())['reason'], 'too-large')
            self.assertFalse(folder.exists())

    def test_ids_never_reach_outside_the_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'images'
            saved = chat_images.save(folder, picture(), set())
            self.assertEqual(chat_images.find(folder, saved['image']), folder / saved['image'])
            (Path(temp) / 'secret.png').write_bytes(b'x')
            for bad in ('../secret.png', 'secret.png', '', None, 5, saved['image'].replace('.jpg', '.png')):
                self.assertIsNone(chat_images.find(folder, bad))

    def test_uploads_no_message_brought_are_cleared_after_a_while(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'images'
            sent, unsent, recent = (chat_images.save(folder, picture(), set())['image'] for _ in range(3))
            old = time.time() - chat_images.UNSENT_SECONDS - 5
            os.utime(folder / sent, (old, old))
            os.utime(folder / unsent, (old, old))
            chat_images.save(folder, picture(), {sent})
            self.assertTrue((folder / sent).exists())
            self.assertFalse((folder / unsent).exists())
            self.assertTrue((folder / recent).exists())


class ChatImageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        shutil.copytree(SKILL, self.root / '.claude' / 'skills' / 'ai-story')
        with patch.object(chat, 'find_claude', return_value='claude.exe'):
            self.hub = ChatHub(self.root, {})
        self.talk = self.hub.mode('talk')

    def use(self, kind):
        provider = {'id': 'fake', 'kind': kind, 'name': '假接口'}
        patcher = patch.object(self.hub.providers, 'resolve', return_value=provider)
        patcher.start()
        self.addCleanup(patcher.stop)
        return provider

    def say(self, text, image=None):
        """What `send` records, without starting the reply thread."""
        self.talk.busy = True
        self.talk._push({'type': 'user', 'text': text, **({'image': image} if image else {})})

    def test_only_talk_and_discussion_on_a_seeing_transport_take_pictures(self):
        self.assertEqual(self.hub.poll(0)['routing']['vision'], {'talk': True, 'discuss': False})  # No book is open.
        self.assertEqual(chat_images.image_note('story', 'claude'), '')
        self.assertIn('這本書', chat_images.image_note('discuss', 'codex'))
        self.assertIn('這本書', chat_images.image_note('discuss', 'antigravity'))
        self.assertNotIn('這本書', chat_images.image_note('talk', 'claude'))
        self.assertNotIn('{when}', chat_images.image_note('talk', 'claude'))
        self.assertIn('## 看圖', self.talk._command()[self.talk._command().index('--system-prompt') + 1])
        with patch.object(self.hub.providers, 'resolve', return_value={'id': 'fake', 'kind': 'antigravity', 'name': '假接口'}):
            self.assertTrue(self.hub.poll(0)['routing']['vision']['talk'])
        for kind in ('grok-build', 'openai-compatible'):
            with self.subTest(kind=kind):
                with patch.object(self.hub.providers, 'resolve', return_value={'id': 'fake', 'kind': kind, 'name': '假接口'}):
                    self.assertFalse(self.hub.poll(0)['routing']['vision']['talk'])
                    self.assertEqual(self.talk.save_image(picture())['reason'], 'no-vision')
                    self.assertEqual(self.talk.send('看這張', image='0' * 32 + '.png')['reason'], 'no-vision')
        self.assertFalse((self.talk.dir / 'images').exists())

    def test_a_message_must_name_a_picture_that_was_uploaded(self):
        self.assertEqual(self.talk.send('看這張', image='0' * 32 + '.png')['reason'], 'no-image')
        self.assertEqual(self.talk.send('看這張', image='../history.json')['reason'], 'no-image')
        self.assertFalse(any(e['type'] == 'user' for e in self.talk.log))
        image = self.talk.save_image(picture())['image']
        with patch.object(chat.threading, 'Thread') as thread:
            self.assertTrue(self.talk.send('  ', image=image)['ok'])
        thread.assert_called_once()
        said = [e for e in self.talk.log if e['type'] == 'user'][-1]
        self.assertEqual((said['text'], said['image']), (chat_images.IMAGE_ONLY, image))
        saved = json.loads((self.talk.dir / 'history.json').read_text(encoding='utf-8'))
        self.assertEqual(saved[-1]['image'], image)

    def test_claude_gets_the_picture_as_an_image_block_only_with_the_message_that_brings_it(self):
        image = self.talk.save_image(picture(mode='RGBA'))['image']
        self.say('我畫的，你看', image)
        first = claude_proc()
        with patch.object(chat.subprocess, 'Popen', return_value=first) as spawn:
            self.talk._run('我畫的，你看')
        cmd = spawn.call_args.args[0]
        self.assertEqual(cmd[cmd.index('--input-format') + 1], 'stream-json')
        message = json.loads(first.stdin.write.call_args.args[0])
        block, words = message['message']['content']
        self.assertEqual(block['source']['media_type'], 'image/png')
        self.assertEqual(Image.open(io.BytesIO(__import__('base64').b64decode(block['source']['data']))).size, (40, 30))
        self.assertIn('我畫的，你看', words['text'])
        self.assertTrue(words['text'].endswith(chat_images.IMAGE_NOW))
        self.assertEqual(self.talk.log[-1]['lines'][0]['zh'], '好漂亮的畫。')
        self.say('謝謝')
        second = claude_proc()
        with patch.object(chat.subprocess, 'Popen', return_value=second) as spawn:
            self.talk._run('謝謝')
        self.assertNotIn('--input-format', spawn.call_args.args[0])
        self.assertIn('--resume', spawn.call_args.args[0])
        self.assertTrue(second.stdin.write.call_args.args[0].endswith('謝謝'))

    def test_codex_is_handed_a_recent_picture_again_until_the_talk_moves_on(self):
        provider = self.use('codex')
        image = self.talk.save_image(picture())['image']
        path = self.talk.image_path(image)

        def turn(text, picture_id=None):
            self.say(text, picture_id)
            with patch.object(ProviderRunner, 'complete', return_value=REPLY) as complete:
                self.talk._run_provider(text, provider)
            return complete.call_args

        call = turn('這是今天畫的', image)
        self.assertEqual(call.kwargs['images'], [path])
        self.assertTrue(call.args[1].endswith('這是今天畫的' + chat_images.IMAGE_NOW))
        self.assertIn('## 看圖', call.args[0])
        call = turn('右邊那個人呢？')
        self.assertEqual(call.kwargs['images'], [path])
        self.assertTrue(call.args[1].endswith(chat_images.IMAGE_EARLIER))
        self.assertIn('這是今天畫的' + chat_images.IMAGE_MARK, call.args[1])
        for _ in range(chat_images.EARLIER_REACH // 2):
            call = turn('換個話題')
        self.assertNotIn('images', call.kwargs)
        self.assertNotIn('圖片也附在這裡', call.args[1])

    def test_codex_command_carries_each_picture_ahead_of_the_prompt(self):
        proc = Mock()
        proc.returncode = 0
        with patch.object(ProviderSettings, 'executable', return_value='codex.exe'), patch(
                'provider_runner.subprocess.Popen', return_value=proc) as spawn, patch.object(
                ProviderRunner, '_collect', return_value=json.dumps(
                    {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': REPLY}})):
            ProviderRunner({'kind': 'codex', 'name': 'codex'}).complete('角色書', '你好', {}, images=[Path('a.png'), Path('b.jpg')])
        cmd = spawn.call_args.args[0]
        self.assertEqual(cmd[1:6], ['exec', '-i', 'a.png', '-i', 'b.jpg'])
        self.assertEqual(cmd[-1], '-')

    def test_antigravity_stages_pictures_in_its_working_folder_for_read_file(self):
        first_bytes = picture(mode='RGBA')
        second_bytes = picture(kind='JPEG')
        first = self.root / 'first.png'
        second = self.root / 'second.jpg'
        first.write_bytes(first_bytes)
        second.write_bytes(second_bytes)
        staged = {}

        def fake_popen(cmd, **kwargs):
            cwd = Path(kwargs['cwd'])
            staged.update({p.name: p.read_bytes() for p in cwd.iterdir()})
            proc = Mock()
            proc.returncode = 0
            return proc

        result_json = json.dumps({'event': 'result', 'result': {'status': 'SUCCESS', 'response': REPLY}})
        with patch.object(ProviderSettings, 'executable', return_value='agy.exe'), patch(
                'provider_runner.subprocess.Popen', side_effect=fake_popen), patch.object(
                ProviderRunner, '_collect', return_value=result_json) as collect:
            ProviderRunner({'kind': 'antigravity', 'name': 'antigravity'}).complete(
                '角色書', '你好', {}, images=[first, second])
        self.assertEqual(staged, {'image-1.png': first_bytes, 'image-2.jpg': second_bytes})
        payload = json.loads(collect.call_args.args[0])
        self.assertEqual(payload['event'], 'user')
        content = payload['message']['content']
        self.assertIn('image-1.png', content)
        self.assertIn('image-2.jpg', content)
        self.assertIn('read_file', content)

        staged.clear()
        with patch.object(ProviderSettings, 'executable', return_value='agy.exe'), patch(
                'provider_runner.subprocess.Popen', side_effect=fake_popen), patch.object(
                ProviderRunner, '_collect', return_value=result_json) as collect:
            ProviderRunner({'kind': 'antigravity', 'name': 'antigravity'}).complete('角色書', '你好', {})
        self.assertEqual(staged, {})
        self.assertNotIn('read_file', json.loads(collect.call_args.args[0])['message']['content'])

    def test_antigravity_gets_a_prompt_past_its_message_limit_as_several_turns(self):
        from provider_runner import AGY_MESSAGE_BYTES, antigravity_messages
        self.assertEqual(antigravity_messages('角色書\n\n---\n\n你好'), ['角色書\n\n---\n\n你好'])
        book = '\n\n'.join(f'第 {n} 段。' + '字' * 900 for n in range(150))
        proc = Mock()
        proc.returncode = 0

        def result(text):
            return json.dumps({'event': 'result', 'result': {'status': 'SUCCESS', 'response': text}})

        def run(out):
            with patch.object(ProviderSettings, 'executable', return_value='agy.exe'), patch(
                    'provider_runner.subprocess.Popen', return_value=proc), patch.object(
                    ProviderRunner, '_collect', return_value=out) as collect:
                reply = ProviderRunner({'kind': 'antigravity', 'name': 'antigravity'}).complete(book, '使用者：最後這句', {})
            return reply, [json.loads(line)['message']['content'] for line in collect.call_args.args[0].splitlines()]

        reply, turns = run('\n'.join(map(result, ('好', '好', REPLY))))
        self.assertEqual(reply, REPLY)
        self.assertEqual(len(turns), 3)
        for turn in turns:
            self.assertLess(len(turn.encode('utf-8')), AGY_MESSAGE_BYTES + 500)
        for turn in turns[:-1]:
            self.assertIn('只回一個字', turn)
        self.assertTrue(turns[-1].endswith('使用者：最後這句'))
        self.assertNotIn('只回一個字', turns[-1])
        # Nothing is lost or repeated between the turns.
        joined = ''.join(t.split('）\n\n', 1)[1].split('\n\n（資料還沒給完')[0] for t in turns)
        self.assertEqual(joined.replace('\n', ''), (book + '\n\n---\n\n使用者：最後這句').replace('\n', ''))
        # The CLI stopped after an acknowledgement: that is not her reply.
        with self.assertRaises(ValueError):
            run('\n'.join(map(result, ('好', '好'))))

    def test_antigravity_is_handed_a_recent_picture_again_until_the_talk_moves_on(self):
        provider = self.use('antigravity')
        image = self.talk.save_image(picture())['image']
        path = self.talk.image_path(image)

        def turn(text, picture_id=None):
            self.say(text, picture_id)
            with patch.object(ProviderRunner, 'complete', return_value=REPLY) as complete:
                self.talk._run_provider(text, provider)
            return complete.call_args

        call = turn('這是今天畫的', image)
        self.assertEqual(call.kwargs['images'], [path])
        self.assertTrue(call.args[1].endswith('這是今天畫的' + chat_images.IMAGE_NOW))
        self.assertIn('## 看圖', call.args[0])
        call = turn('右邊那個人呢？')
        self.assertEqual(call.kwargs['images'], [path])
        self.assertTrue(call.args[1].endswith(chat_images.IMAGE_EARLIER))
        for _ in range(chat_images.EARLIER_REACH // 2):
            call = turn('換個話題')
        self.assertNotIn('images', call.kwargs)

    def test_starting_over_clears_the_pictures(self):
        image = self.talk.save_image(picture())['image']
        self.assertTrue(self.talk.image_path(image))
        self.assertTrue(self.talk.reset()['ok'])
        self.assertIsNone(self.talk.image_path(image))


class ChatImageApiTests(unittest.TestCase):
    setUp = test_characters.CharacterTests.setUp

    def test_upload_show_and_send(self):
        base = '/c/gpt/api'
        talk = self.app.state.players['gpt'].state.runtime.chat.mode('talk')
        refused = self.client.post(base + '/chat/image?mode=story', content=picture())
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(self.client.post(base + '/chat/image?mode=talk', content=b'not a picture').json()['reason'], 'not-image')
        self.assertEqual(self.client.post(base + '/chat/image?mode=discuss', content=picture()).json()['reason'], 'no-book')
        saved = self.client.post(base + '/chat/image?mode=talk', content=picture(), headers={'Content-Type': 'image/png'}).json()
        self.assertTrue(saved['ok'])
        shown = self.client.get(base + f'/chat/image?mode=talk&id={saved["image"]}')
        self.assertEqual((shown.status_code, shown.headers['content-type']), (200, 'image/jpeg'))
        self.assertEqual(self.client.get(base + '/chat/image?mode=talk&id=../history.json').status_code, 404)
        # The other character's conversation has no such picture.
        self.assertEqual(self.client.get(f'/c/claude/api/chat/image?mode=talk&id={saved["image"]}').status_code, 404)
        with patch.object(chat.threading, 'Thread'):
            sent = self.client.post(base + '/chat', json={'mode': 'talk', 'text': '', 'image': saved['image']}).json()
        self.assertTrue(sent['ok'])
        self.assertEqual(talk.log[-1]['image'], saved['image'])
        talk.busy = False


if __name__ == '__main__':
    unittest.main()
