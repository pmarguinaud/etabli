"""Small helpers shared by all modules. Python 3.6 compatible, standard library only."""

import codecs
import fcntl
import hashlib
import io
import os
import shlex
import subprocess
import sys

from . import __version__

CODE_DIR = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


class Die(Exception):
    """An error reported to the user without a traceback."""


def die(msg):
    raise Die(msg)


def info(msg):
    sys.stderr.write('etabli: %s\n' % msg)
    sys.stderr.flush()


def warn(msg):
    sys.stderr.write('etabli: warning: %s\n' % msg)
    sys.stderr.flush()


# subprocess arguments: output read as UTF-8 text, whatever the locale
TEXT = {'encoding': 'utf-8', 'errors': 'surrogateescape'}


def open_text(path, mode='r'):
    """open() for text, always UTF-8: with LANG=C, Python 3.6 would read the files as ASCII."""
    return open(path, mode, **TEXT)


def utf8_output():
    """Make stdout and stderr accept any text when the locale has no UTF-8 (Python 3.6 with LANG=C)."""
    for name in ('stdout', 'stderr'):
        s = getattr(sys, name)
        if s is not None and codecs.lookup(s.encoding or 'ascii').name != 'utf-8':
            line = s.line_buffering
            setattr(sys, name, io.TextIOWrapper(s.detach(), line_buffering=line, **TEXT))


def quote(argv):
    return ' '.join(shlex.quote(a) for a in argv)


def run(argv, env=None, capture=False, check=True, cwd=None):
    """Run a command; return the CompletedProcess (stdout as text when capture is True)."""
    kw = dict(TEXT, env=env, cwd=cwd)
    if capture:
        kw['stdout'] = subprocess.PIPE
        kw['stderr'] = subprocess.PIPE
    try:
        p = subprocess.run(argv, **kw)
    except OSError as e:
        die('cannot run %s: %s' % (argv[0], e))
    if check and p.returncode != 0:
        msg = 'command failed (exit code %d): %s' % (p.returncode, quote(argv))
        if capture and p.stderr:
            msg += '\n' + p.stderr.rstrip()
        die(msg)
    return p


def sha256(path, bufsize=1 << 20):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            b = f.read(bufsize)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def write_text(path, text, mode=None):
    """Write a file atomically (temporary file + rename)."""
    tmp = path + '.tmp%d' % os.getpid()
    with open_text(tmp, 'w') as f:
        f.write(text)
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, path)


def read_text(path):
    with open_text(path) as f:
        return f.read()


def atomic_symlink(target, link):
    """Point link to target, replacing any existing link atomically."""
    tmp = link + '.tmp%d' % os.getpid()
    if os.path.lexists(tmp):
        os.unlink(tmp)
    os.symlink(target, tmp)
    os.replace(tmp, link)


class Lock(object):
    """Exclusive lock on a file, held for the duration of a with-block."""

    def __init__(self, path, what):
        self.path = path
        self.what = what
        self.fh = None

    def __enter__(self):
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        self.fh = open_text(self.path, 'a')
        try:
            fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.fh.close()
            die('%s is locked by another etabli process (%s)' % (self.what, self.path))
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.fh, fcntl.LOCK_UN)
        self.fh.close()
        return False


def code_version():
    """The code release: git describe when running from a clone, else the package version."""
    if os.path.isdir(os.path.join(CODE_DIR, '.git')):
        try:
            p = subprocess.run(['git', '-C', CODE_DIR, 'describe', '--tags', '--always', '--dirty'],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               **TEXT)
            if p.returncode == 0 and p.stdout.strip():
                return '%s (%s)' % (__version__, p.stdout.strip())
        except OSError:
            pass
    return __version__


def is_under(path, top):
    """True if path is top or below it (both absolute)."""
    path = os.path.normpath(path)
    top = os.path.normpath(top)
    return path == top or path.startswith(top.rstrip('/') + '/')
