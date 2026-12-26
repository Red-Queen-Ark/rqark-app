import socket
import subprocess
import sys


def default_device_name() -> str:
    if sys.platform == 'darwin':
        name = _scutil('ComputerName')
        if name:
            return name
    try:
        return socket.gethostname()
    except OSError:
        return ''


def _scutil(key: str) -> str:
    try:
        result = subprocess.run(['scutil', '--get', key], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return ''
    return result.stdout.strip() if result.returncode == 0 else ''
