"""A stand-in for a CLI child process: takes the prompt on stdin and prints `out` line by line."""
import io
from unittest.mock import Mock


def cli_proc(out: str, code: int = 0) -> Mock:
    proc = Mock(returncode=code)
    proc.stdout = io.StringIO(out)
    proc.stderr = io.StringIO('')
    proc.poll.return_value = code
    proc.wait.return_value = code
    return proc


def sent(proc: Mock) -> str:
    """What the runner wrote to the child's stdin."""
    return ''.join(call.args[0] for call in proc.stdin.write.call_args_list)
