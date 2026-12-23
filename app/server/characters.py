"""Character manifests and voice facades over one GPU synthesis queue."""
from pathlib import Path
from types import SimpleNamespace
import json
import threading
from tts_config import audio_profile, voice_references
from voice_file import silent_seconds, write_silence

ROOT = Path(__file__).resolve().parents[2]

def load_characters(root: Path = ROOT) -> list[dict]:
    result = []
    for folder in sorted((root / 'characters').iterdir()):
        manifest = folder / 'character.json'
        if not manifest.is_file():
            continue
        item = json.loads(manifest.read_text(encoding='utf-8'))
        if item['id'] != folder.name or not folder.name.isascii() or not folder.name.isalnum():
            raise ValueError(f'Invalid character identifier: {folder.name}')
        item['folder'] = folder
        for field in ('persona', 'voice', 'portrait', 'rig', 'background_day', 'background_night', 'psd'):
            path = (folder / item[field]).resolve()
            if not path.is_relative_to(folder.resolve()):
                raise ValueError(f'Character path escapes folder: {field}')
        result.append(item)
    if not result:
        raise ValueError('No character manifests found')
    return result

def spoken_names(characters: list[dict]) -> list[tuple[str, str]]:
    """The rooms whose Japanese name is not their Chinese one (`room_ja` beside `room`), longest
    first. A spoken line that kept the Chinese name is said by the Japanese one: the voice would
    otherwise guess a reading for the characters anew each time."""
    found = {c['room']: c['room_ja'] for c in characters
             if c.get('room') and c.get('room_ja') and c['room'] != c['room_ja']}
    return sorted(found.items(), key=lambda pair: -len(pair[0]))


class CharacterEngine:
    def __init__(self, broker, config: dict):
        self.broker = broker
        # Every character's room, not only hers: a guest says the host's room in her own voice.
        self.spoken_names = list(config.get('spoken_names') or ())
        self.character_id = config['character_id']
        self.voice = Path(config['voice']).resolve()
        self.references = voice_references(self.voice)
        self.audio_profile = audio_profile(config, self.references)

    @property
    def silent(self) -> bool:
        """No reference audio has been put in her folder: her lines are shown, not spoken."""
        return not self.references

    def request(self, path, text, emotion, priority):
        if self.silent:
            return self._request_silence(Path(path), text, priority)
        # A fallback for lines the checks do not reach (a guest naming the host's room): only what
        # the voice is given changes, the line on screen and its file keep what was written.
        for name, reading in self.spoken_names:
            text = text.replace(name, reading)
        return self.broker.request(path, text, emotion, priority, voice=str(self.voice),
                                   character_id=self.character_id)

    def _request_silence(self, path: Path, text: str, priority: int):
        """Stand in for a line with silence as long as reading it takes, so every player keeps its
        pace, pause and skip. Only what is about to be played is written (NOW and SOON); lines
        queued further ahead are left until they are asked for."""
        if path.exists():
            return None
        job = SimpleNamespace(done=threading.Event(), error=None, path=path)
        if priority <= 1:
            try:
                write_silence(path, silent_seconds(text))
            except (OSError, RuntimeError) as exc:
                job.error = str(exc)
        job.done.set()
        return job

    def focus(self, folder):
        self.broker.focus(folder)

    def drop(self, folder):
        self.broker.drop(folder)

    def keep(self, folder, names):
        self.broker.keep(folder, names)

    def status(self):
        return {**self.broker.status(), 'audio_profile': self.audio_profile,
                'references': len(self.references), 'voice': self.voice.name, 'silent': self.silent}
