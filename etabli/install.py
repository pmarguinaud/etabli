"""compiler add, libs install, status, debug: build components inside the current image (or on the host, for a
native label).

A component is installed directly into its final prefix (installers and libtool record their prefix in what they
install, so building elsewhere and renaming would break them). It counts as installed only when
<prefix>/.etabli.json exists; a prefix without it is partial and is removed before the next attempt.

Builds run in <tmp>/build/<label>/<component id>/:

    src/              the unpacked sources (recipes may use other directories)
    .etabli/env.sh    the build environment: compiler module, PREFIX, SRC, NTHREAD, ...
    .etabli/info.json what is being built, with which image
    .etabli/step      the step being run
    .etabli/log       the output of every step

The build directory is removed after a success, and kept after a failure (see `etabli debug`).
"""

import fcntl
import fnmatch
import html.parser
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

from . import image, modules, runtime
from .catalogue import Catalogue
from .run import select
from .util import (CODE_DIR, TEXT, Die, code_version, die, info, open_text, quote, read_text, sha256, warn,
                   write_text)

MARKER = '.etabli.json'
DATA = os.path.join(CODE_DIR, 'etabli', 'data')
RECIPE_COMMON = os.path.join(CODE_DIR, 'recipes', 'common.sh')
STEPS = ('extract', 'configure', 'build', 'install', 'check')
FAILURE_MODES = ('ask', 'shell', 'xterm', 'abort')


# --- state of a component ---------------------------------------------------

def prefix(lab, comp):
    return os.path.join(lab.dir, comp.id)


def state(lab, comp):
    p = prefix(lab, comp)
    if os.path.isfile(os.path.join(p, MARKER)):
        return 'installed'
    if os.path.lexists(p):
        return 'partial'
    return 'absent'


def build_dir(cfg, lab, comp_id):
    return os.path.join(cfg.tmp(), 'build', lab.name, comp_id)


# chmod/touch processes running at once: on a parallel file system (Lustre), each change waits for the metadata server
CHMOD_JOBS = 8


def _run_found(path, find_args, cmd):
    """Run cmd on the files that `find path find_args` lists, CHMOD_JOBS at a time; True if all went well."""
    find = subprocess.Popen(['find', path] + find_args + ['-print0'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    rc = subprocess.call(['xargs', '-0', '-r', '-P', str(CHMOD_JOBS), '-n', '256'] + cmd, stdin=find.stdout)
    find.stdout.close()
    return (find.wait() == 0) and (rc == 0)


def _chmod_found(path, find_args, mode):
    """chmod mode the files that `find path find_args` lists, in parallel; True if all went well."""
    return _run_found(path, find_args, ['chmod', mode])


def stamp_access(path):
    """Set the access time of everything in path to now, keeping modification times (touch -a; -h: links themselves).
    Vendor installers (Intel) keep their files' original times, months old: a scratch purge based on access time
    would take a fresh install for an unused one, and delete it at its next run. This only restarts the clock: an
    installed tree must not live on a purged file system."""
    if not _run_found(path, [], ['touch', '-a', '-h', '-c']):
        warn('%s: could not set the access time of every file' % path)


def make_read_only(path):
    """chmod -R a-w, only for what has a write bit, in parallel."""
    if not _chmod_found(path, ['!', '-type', 'l', '-perm', '/222'], 'a-w'):
        subprocess.call(['chmod', '-R', 'a-w', path])


def remove_tree(path):
    """rm -rf, also for read-only trees."""
    if not os.path.lexists(path):
        return
    if os.path.isdir(path) and not os.path.islink(path):
        # deleting a file needs write permission on its directory, not on the file: directories only, and only those
        # that lack it (none, usually, in a build directory)
        _chmod_found(path, ['-type', 'd', '!', '-perm', '-u+w'], 'u+w')
        try:
            shutil.rmtree(path)
        except OSError:
            # a directory etabli could not read or enter
            subprocess.call(['chmod', '-R', 'u+rwx', path])
            shutil.rmtree(path)
    else:
        os.unlink(path)


def _remove_empty_parents(path, top):
    d = os.path.dirname(path)
    while d.startswith(top.rstrip('/') + '/'):
        try:
            os.rmdir(d)
        except OSError:
            return
        d = os.path.dirname(d)


# --- sources ----------------------------------------------------------------

def _opener(cfg):
    proxy = cfg.get('build', 'proxy', '')
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({'http': proxy, 'https': proxy}))
    return urllib.request.build_opener(*handlers)


def _download(cfg, url, dest):
    part = dest + '.partial'
    info('downloading %s' % url)
    try:
        with _opener(cfg).open(url, timeout=120) as r, open(part, 'wb') as f:
            total = int(r.headers.get('Content-Length') or 0)
            done = 0
            shown = -1
            t0 = time.time()
            while True:
                b = r.read(1 << 22)
                if not b:
                    break
                f.write(b)
                done += len(b)
                if total and sys.stderr.isatty():
                    pc = done * 100 // total
                    if pc != shown:
                        shown = pc
                        rate = done / max(time.time() - t0, 1e-3) / 1e6
                        sys.stderr.write('\r  %3d%% of %.1f GB, %.0f MB/s ' % (pc, total / 1e9, rate))
                        sys.stderr.flush()
        if total and sys.stderr.isatty():
            sys.stderr.write('\n')
        if total and done != total:
            die('download of %s incomplete: %d of %d bytes' % (url, done, total))
    except (OSError, ValueError) as e:
        if os.path.exists(part):
            os.unlink(part)
        die('cannot download %s: %s' % (url, e))
    return part


class _Links(html.parser.HTMLParser):

    def __init__(self):
        html.parser.HTMLParser.__init__(self)
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            for k, v in attrs:
                if k == 'href' and v:
                    self.links.append(v)


def resolve(cfg, entry, sources):
    """For an entry with index and pattern instead of url: set its url and file.

    A file of sources matching the pattern is used without network access; otherwise the index (a directory listing)
    must have exactly one matching file."""
    if entry.url:
        return
    names = sorted(f for f in os.listdir(sources) if fnmatch.fnmatchcase(f, entry.pattern)
                   and not f.endswith(('.sha256', '.partial'))) if os.path.isdir(sources) else []
    where = sources
    if not names:
        info('looking for %s in %s' % (entry.pattern, entry.index))
        try:
            with _opener(cfg).open(entry.index, timeout=120) as r:
                text = r.read().decode('utf-8', 'replace')
        except (OSError, ValueError) as e:
            die('cannot read %s: %s' % (entry.index, e))
        p = _Links()
        p.feed(text)
        names = sorted(set(n for n in (urllib.parse.unquote(urllib.parse.urlsplit(h).path.rstrip('/').split('/')[-1])
                                       for h in p.links)
                           if n and fnmatch.fnmatchcase(n, entry.pattern)))
        where = entry.index
    if not names:
        die('%s %s: no file matching %s in %s' % (entry.name, entry.version, entry.pattern, where))
    if len(names) > 1:
        die('%s %s: several files match %s in %s: %s\n  choose one with url = ... in a [%s %s] section'
            % (entry.name, entry.version, entry.pattern, where, ' '.join(names), entry.name, entry.version))
    entry.file = names[0]
    entry.url = urllib.parse.urljoin(entry.index.rstrip('/') + '/', urllib.parse.quote(entry.file))
    info('%s %s: %s' % (entry.name, entry.version, entry.url))


def fetch(cfg, entry):
    """Return the path of the entry's file in [paths] sources, downloading and checking it if needed.

    The file is checked against the catalogue's sha256. Without one, the sha256 of the first copy is recorded
    in <file>.sha256 next to it, and later uses (other labels, other compilers) must match it."""
    sources = cfg.get('paths', 'sources')
    os.makedirs(sources, exist_ok=True)
    resolve(cfg, entry, sources)
    dest = os.path.join(sources, entry.file)
    record = dest + '.sha256'
    expected, source = entry.sha256, 'the catalogue'
    if not expected and os.path.isfile(record):
        expected, source = read_text(record).split()[0].lower(), record
    again = 'remove it' + ('' if expected == entry.sha256 else ' and %s' % record) + ' to download it again'
    if os.path.isfile(dest):
        got = sha256(dest)
        if expected and got != expected:
            die('%s: sha256 %s, %s says %s; %s' % (dest, got, source, expected, again))
    else:
        part = _download(cfg, entry.url, dest)
        got = sha256(part)
        if expected and got != expected:
            os.unlink(part)
            die('%s: downloaded file has sha256 %s, %s says %s' % (entry.url, got, source, expected))
        os.replace(part, dest)
    if not expected:
        write_text(record, '%s  %s\n' % (got, entry.file))
        warn('%s %s: no sha256 in the catalogue; recorded %s in %s\n'
             '  compare it with the vendor\'s if one is published, and pin it in a [%s %s] section'
             % (entry.name, entry.version, got, record, entry.name, entry.version))
    entry.checked_sha256 = got
    return dest


def check_space(cfg, comp):
    need = comp.entry.disk
    if not need:
        return
    for what, path in (('[paths] tmp', cfg.tmp()), ('[paths] root', cfg.root())):
        d = path
        while not os.path.exists(d):
            d = os.path.dirname(d)
        free = shutil.disk_usage(d).free / 1e9
        if free < need:
            die('%s: %.0f GB free in %s (%s), %s needs about %.0f GB'
                % (comp.module, free, path, what, comp.id, need))


# --- the build of one component ------------------------------------------------

def _shell_assign(name, value):
    return 'export %s=%s\n' % (name, quote([value]))


def recipe_steps(recipe):
    """The steps a recipe defines, in order (read with the host's bash: recipes only define functions)."""
    if not os.path.isfile(recipe):
        die('no recipe %s' % recipe)
    script = ('source %s && source %s && for s in ${ETABLI_STEPS:-%s}; do '
              'declare -F step_$s > /dev/null && echo $s; done'
              % (quote([RECIPE_COMMON]), quote([recipe]), ' '.join(STEPS)))
    p = subprocess.run(['bash', '-c', script], stdout=subprocess.PIPE, **TEXT)
    if p.returncode != 0:
        die('cannot read the steps of %s' % recipe)
    steps = p.stdout.split()
    for s in steps:
        if s not in STEPS:
            die('%s: unknown step %s (known: %s)' % (recipe, s, ' '.join(STEPS)))
    return steps


class Build(object):
    """The build of one component in one label, with the label's current image."""

    def __init__(self, cfg, cat, lab, comp, rev, img, verbose=False):
        self.cfg = cfg
        self.cat = cat
        self.lab = lab
        self.comp = comp
        self.rev = rev
        self.image = img
        self.verbose = verbose
        self.rt = runtime.for_label(cfg, lab)
        self.prefix = prefix(lab, comp)
        self.dir = build_dir(cfg, lab, comp.id)
        self.meta = os.path.join(self.dir, '.etabli')
        self.log = os.path.join(self.meta, 'log')
        self.steps = recipe_steps(comp.entry.recipe)
        if 'install' not in self.steps:
            die('%s: the recipe has no install step' % comp.entry.recipe)
        self.tarball = None

    # environment ------------------------------------------------------------

    def env_script(self, tarball):
        c = self.comp
        e = c.entry
        s = '# Build environment of %s, written by etabli %s\n' % (c.id, code_version())
        s += '# sourced by the build steps and by the debug shell, inside the image\n\n'
        values = [
            ('ETABLI_CODE', CODE_DIR),
            ('ETABLI_ROOT', self.cfg.root()),
            ('ETABLI_LABEL', self.lab.name),
            ('ETABLI_REVISION', image.rev_name(self.rev)),
            ('ETABLI_COMPONENT', c.id),
            ('ETABLI_NAME', c.name),
            ('ETABLI_VERSION', c.version),
            ('ETABLI_RECIPE', e.recipe),
            ('ETABLI_MODULEPATH', os.path.join(self.lab.dir, 'modulefiles', 'core')),
            ('ETABLI_MODULES_INIT', self.lab.modules_init()),
            ('ETABLI_NATIVE', '1' if self.lab.native else ''),
            ('ETABLI_GCC_INSTALL_DIR', self.lab.native_info().get('gcc_install_dir', '') if self.lab.native else ''),
            ('ETABLI_COMPILER', c.compiler.module if c.compiler else ''),
            ('ETABLI_COMPILER_NAME', c.compiler.name if c.compiler else ''),
            ('ETABLI_COMPILER_VERSION', c.compiler.version if c.compiler else ''),
            ('BUILD', self.dir),
            ('SRC', os.path.join(self.dir, 'src')),
            ('PREFIX', self.prefix),
            ('TARBALL', tarball),
            ('NTHREAD', str(self.cfg.getint('build', 'nthread', 8))),
            ('TMPDIR', os.path.join(self.dir, 'tmp')),
        ]
        values += sorted(e.extra().items())
        for k, v in values:
            s += _shell_assign(k, v)
        s += '\numask 022\n\n'
        s += '# the module command of the label (of the image, or chosen by etabli native init), with only its modules\n'
        s += 'unset -f module ml 2> /dev/null\n'
        s += 'unset LOADEDMODULES _LMFILES_ MODULEPATH\n'
        s += 'source "$ETABLI_MODULES_INIT" || etabli_env_ok=0\n'
        s += 'module use "$ETABLI_MODULEPATH"\n'
        s += 'etabli_env_ok=1\n'
        loads = []
        if c.compiler:
            loads.append(c.compiler.module)
        loads += [r.module for r in c.requires]
        for m in loads:
            s += 'module load %s || etabli_env_ok=0\n' % m
        return s

    def container_env(self, extra=None):
        # HOME is set by the runtime itself
        env = {'USER': os.environ.get('USER', ''), 'LOGNAME': os.environ.get('LOGNAME', ''),
               'TERM': os.environ.get('TERM', 'dumb'), 'LANG': 'C.UTF-8', 'ETABLI_BUILD': self.dir}
        env.update(extra or {})
        return env

    def binds(self):
        b = [self.cfg.root(), self.cfg.tmp()]
        sources = self.cfg.get('paths', 'sources')
        if os.path.isdir(sources):
            b.append(sources + ':' + sources + ':ro')
        b.append(CODE_DIR + ':' + CODE_DIR + ':ro')
        # nested binds are fine; avoid binding the same source twice
        out = []
        for spec in b:
            if spec.split(':')[0] not in [o.split(':')[0] for o in out]:
                out.append(spec)
        return out

    def argv(self, inner, pwd=None):
        from . import run
        specs, home = self.binds(), None
        if self.rt.isolates and (runtime.home_mode(self.cfg) == 'label'):
            # the label's home, as in shell and exec (no ~/.cache, ~/.local... of the user's home)
            path = os.path.abspath(os.path.expanduser('~'))
            lab_home = run.label_home_dir(self.lab)
            backing, specs = run.home_specs(self.cfg, self.lab, lab_home, specs, self.rt.home_paths(path))
            home = (backing, path)
        return self.rt.exec_argv(self.image, inner, binds=specs, pwd=pwd or self.dir, cleanenv=True, home=home)

    # running ----------------------------------------------------------------

    def prepare(self, tarball):
        remove_tree(self.dir)
        for d in (self.meta, os.path.join(self.dir, 'tmp')):
            os.makedirs(d)
        write_text(os.path.join(self.meta, 'env.sh'), self.env_script(tarball))
        write_text(os.path.join(self.meta, 'info.json'), json.dumps({
            'component': self.comp.id, 'module': self.comp.module, 'label': self.lab.name,
            'revision': image.rev_name(self.rev), 'image': self.image, 'steps': self.steps,
            'code': code_version()}, indent=1) + '\n')
        write_text(self.log, '')

    def run_step(self, step):
        write_text(os.path.join(self.meta, 'step'), step + '\n')
        info('%s: %s' % (self.comp.id, step))
        cmd = self.argv(['bash', os.path.join(DATA, 'run-step.sh'), self.dir, step])
        env = self.rt.host_env(container=self.container_env(), clean=True)
        with open_text(self.log, 'a') as log:
            log.write('\n===== etabli: step %s, %s\n===== %s\n'
                      % (step, time.strftime('%Y-%m-%dT%H:%M:%S'), quote(cmd)))
            log.flush()
            if not self.verbose:
                return subprocess.call(cmd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            p = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT)
            for line in iter(p.stdout.readline, b''):
                log.write(line.decode('utf-8', 'replace'))
                sys.stdout.buffer.write(line)
                sys.stdout.flush()
            return p.wait()

    def after_install(self):
        """Write the modulefile, so that the check step can load it."""
        modules.write(self.cat, self.lab, self.comp)

    def finish(self):
        c = self.comp
        e = c.entry
        rec = {
            'component': c.id, 'module': c.module, 'url': e.url, 'file': e.file, 'sha256': getattr(e, 'checked_sha256', e.sha256),
            'label': self.lab.name, 'revision': image.rev_name(self.rev),
            'compiler': c.compiler.module if c.compiler else None,
            'requires': [r.id for r in c.requires],
            'code': code_version(), 'user': os.environ.get('USER', ''),
            'date': time.strftime('%Y-%m-%dT%H:%M:%S'),
        }
        log_dest = os.path.join(self.prefix, '.etabli.log')
        shutil.copyfile(self.log, log_dest)
        group = self.cfg.get('build', 'group', '')
        if group:
            subprocess.call(['chgrp', '-R', group, self.prefix])
        write_text(os.path.join(self.prefix, MARKER), json.dumps(rec, indent=1) + '\n')
        stamp_access(self.prefix)
        # installed trees are read-only: nothing changes them by mistake
        make_read_only(self.prefix)
        remove_tree(self.dir)
        _remove_empty_parents(self.dir, self.cfg.tmp())
        info('%s: installed' % c.id)

    def go(self, on_failure, start=None):
        """Run the steps from start (default: a fresh extraction). Returns True when installed."""
        steps = self.steps
        i = steps.index(start) if start else 0
        while i < len(steps):
            step = steps[i]
            rc = self.run_step(step)
            if rc == 0:
                if step == 'install':
                    self.after_install()
                i += 1
                continue
            choice = failure(self, step, rc, on_failure)
            if choice == 'resume':
                continue
            if choice == 'restart':
                remove_tree(self.prefix)
                self.prepare(self.tarball)
                i = 0
                continue
            die('%s failed at step %s; build directory kept: %s\n'
                'investigate with: etabli debug %s\n'
                'then try again with: etabli %s'
                % (self.comp.id, step, self.dir, self.comp.id, retry_hint(self.comp)))
        self.finish()
        return True


def retry_hint(comp):
    if comp.kind == 'compiler':
        return 'compiler add %s %s' % (comp.name, comp.version)
    if comp.compiler:
        return 'libs install %s --only %s' % (comp.compiler.module, comp.name)
    return 'libs install %s' % comp.module


# --- failure handling ---------------------------------------------------------

def _tail(path, n=30):
    try:
        with open(path, 'rb') as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 64 * 1024))
            lines = f.read().decode('utf-8', 'replace').splitlines()
    except OSError:
        return ''
    return '\n'.join(lines[-n:])


def interactive():
    return sys.stdin.isatty() and sys.stdout.isatty()


def debug_argv(b, step):
    """Runtime command for an interactive shell in the build environment."""
    rc = os.path.join(DATA, 'debug.rc')
    return b.argv(['bash', '--rcfile', rc, '-i']), b.rt.host_env(container=b.container_env({'ETABLI_DEBUG_STEP': step}),
                                                               clean=True)


def open_shell(b, step, mode):
    """Open the debug shell in this terminal (shell) or in a new xterm. Returns False if it could not."""
    cmd, env = debug_argv(b, step)
    if mode == 'xterm':
        if not os.environ.get('DISPLAY'):
            warn('DISPLAY is not set: no xterm')
            return False
        if not shutil.which('xterm'):
            warn('xterm not found on this host')
            return False
        title = 'etabli debug %s @ %s' % (b.comp.module, step)
        info('debug shell opened in an xterm; etabli waits for it to close')
        subprocess.call(['xterm', '-T', title, '-e'] + cmd, env=env)
        return True
    info('opening a shell in the image (exit it to continue)')
    subprocess.call(cmd, env=env)
    return True


def _ask(question, choices, default):
    while True:
        try:
            a = input(question).strip().lower()
        except EOFError:
            return default
        if not a:
            return default
        for c in choices:
            if c.startswith(a[0]):
                return c


def failure(b, step, rc, mode):
    """Report a failed step; maybe open a shell. Returns 'resume', 'restart' or 'abort'."""
    sys.stderr.write('\n')
    warn('%s: step %s failed (exit code %d)' % (b.comp.id, step, rc))
    sys.stderr.write('  build directory: %s\n  log:             %s\n' % (b.dir, b.log))
    sys.stderr.write('----- last lines of the log -----\n%s\n---------------------------------\n' % _tail(b.log))
    if mode == 'ask':
        mode = 'shell' if interactive() else 'abort'
    if mode == 'abort':
        return 'abort'
    if not open_shell(b, step, mode):
        return 'abort'
    if not interactive():
        return 'abort'
    return _ask('[r]esume from step %s, [s]tart %s again from a fresh extraction, [a]bort? [a] '
                % (step, b.comp.module), ('resume', 'restart', 'abort'), 'abort')


# --- commands -------------------------------------------------------------------

def _failure_mode(cfg, opt):
    m = opt or cfg.get('build', 'on_failure', 'ask')
    if m not in FAILURE_MODES:
        die('on_failure: expected one of %s, got %r' % (', '.join(FAILURE_MODES), m))
    return m


def install_components(cfg, cat, lab, rev, img, comps, on_failure, verbose=False, resume=False):
    todo = []
    for c in comps:
        st = state(lab, c)
        if st == 'installed':
            info('%s: already installed' % c.id)
            continue
        todo.append(c)
    if not todo:
        return
    for c in todo:
        if (c.kind == 'compiler') and c.entry.base:
            die('%s is a variant of %s/%s, which is not installed: etabli compiler add %s %s'
                % (c.module, c.name, c.install_version, c.name, c.install_version))
    info('to install in %s (%s): %s' % (lab.name, image.rev_name(rev), ' '.join(c.id for c in todo)))
    # download everything first: a missing checksum or a dead link is found before hours of building
    tarballs = {}
    for c in todo:
        tarballs[c.id] = fetch(cfg, c.entry)
    for c in todo:
        for r in c.requires + ([c.compiler] if c.compiler else []):
            if state(lab, r) != 'installed':
                die('%s needs %s, which is not installed' % (c.id, r.id))
        if c.compiler and c.compiler.entry.base and not os.path.isfile(modules.path(lab, c.compiler)):
            # the modulefile of a compiler variant, loaded by the build of its libraries
            write_variant(cat, lab, c.compiler)
        b = Build(cfg, cat, lab, c, rev, img, verbose)
        b.tarball = tarballs[c.id]
        start = None
        if resume and os.path.isfile(os.path.join(b.meta, 'step')):
            start = read_text(os.path.join(b.meta, 'step')).strip()
            if start not in b.steps:
                start = None
        if start:
            info('%s: resuming at step %s in %s' % (c.id, start, b.dir))
        else:
            if state(lab, c) == 'partial':
                warn('%s: removing the partial install %s' % (c.id, b.prefix))
                remove_tree(b.prefix)
                modules.remove(lab, c, cat)
            check_space(cfg, c)
            b.prepare(b.tarball)
        b.go(on_failure, start)


def usable_variants(cat, lab, comp, warn_missing=False):
    """The variants of compiler comp that its install has (a variant may need a CUDA that this version lacks)."""
    modules.discover_variants(lab, comp.entry)
    out = []
    for v in cat.variants(comp):
        missing = modules.missing_paths(cat, lab, v)
        if missing:
            if warn_missing:
                warn('%s: no variant %s: %s not in %s' % (comp.module, v.module, ' '.join(missing), comp.id))
            continue
        out.append(v)
    return out


def write_variant(cat, lab, comp):
    missing = modules.missing_paths(cat, lab, comp)
    if missing:
        die('%s: %s not in %s' % (comp.module, ' '.join(missing), comp.id))
    modules.write(cat, lab, comp)


def compiler_add(cfg, name, version, label=None, libs=True, on_failure=None, verbose=False, resume=False):
    """Install a compiler and its libraries, then the modulefiles of its variants (which share its libraries)."""
    cat = Catalogue(cfg)
    lab, rev, img = select(cfg, label)
    discover_installed(cat, lab)
    comp = cat.compiler(name, version)
    mode = _failure_mode(cfg, on_failure)
    with lab.lock():
        if comp.entry.base:
            # a variant only: its modulefile (and the compiler's libraries, if they are missing)
            if state(lab, comp) != 'installed':
                install_components(cfg, cat, lab, rev, img, [comp], mode, verbose, resume)
            write_variant(cat, lab, comp)
            install_components(cfg, cat, lab, rev, img, cat.libs_of(comp) if libs else [], mode, verbose, resume)
            return
        install_components(cfg, cat, lab, rev, img, [comp] + (cat.libs_of(comp) if libs else []), mode, verbose,
                           resume)
        for v in usable_variants(cat, lab, comp, warn_missing=True):
            write_variant(cat, lab, v)


def discover_installed(cat, lab):
    """Find the variants of the compilers installed in lab (variants = auto), so that their names resolve."""
    for cid in _installed_tree(lab):
        parts = cid.split('/')
        if (parts[0] == 'compilers') and os.path.isfile(os.path.join(lab.dir, cid, MARKER)):
            try:
                modules.discover_variants(lab, cat.entry(parts[1], parts[2]))
            except Die:
                continue


def libs_install(cfg, specs, only=None, label=None, on_failure=None, verbose=False, resume=False):
    cat = Catalogue(cfg)
    lab, rev, img = select(cfg, label)
    discover_installed(cat, lab)
    comps = []
    for spec in specs:
        e = cat.parse_spec(spec)
        if e.kind == 'compiler':
            comp = cat.compiler(e.name, e.version)
            if state(lab, comp) != 'installed':
                die('%s is not installed in %s: etabli compiler add %s %s'
                    % (comp.module, lab.name, comp.name, comp.version))
            comps += cat.libs_of(comp, only)
        else:
            if only:
                die('--only applies to a compiler, not to %s' % spec)
            comps.append(cat.core_lib(e.name, e.version))
    seen = set()
    comps = [c for c in comps if not (c.id in seen or seen.add(c.id))]
    with lab.lock():
        install_components(cfg, cat, lab, rev, img, comps, _failure_mode(cfg, on_failure), verbose, resume)


def _installed_tree(lab):
    """Ids of every prefix below compilers/ and libs/, installed or partial."""
    out = []
    for top, depth in (('compilers', 2), ('libs', 3)):
        base = os.path.join(lab.dir, top)

        def walk(d, rel, n):
            if n == 0:
                out.append('/'.join([top] + rel))
                return
            if not os.path.isdir(d):
                return
            for x in sorted(os.listdir(d)):
                if not x.startswith('.'):
                    walk(os.path.join(d, x), rel + [x], n - 1)
        walk(base, [], depth)
    return out


def status(cfg, label=None):
    labels = [label] if label else image.labels_installed(cfg)
    if not labels:
        print('nothing installed in %s' % cfg.root())
    for name in labels:
        lab = image.Label(cfg, name)
        if lab.native:
            n = lab.native_info()
            print('%s (native: %s, module command: %s %s)'
                  % (name, n.get('os', {}).get('pretty', '?'), n['modules']['kind'], n['modules'].get('version', '')))
        else:
            cur = lab.current()
            print('%s (current image: %s)' % (name, image.rev_name(cur) if cur else 'none'))
        bdir = os.path.join(cfg.tmp(), 'build', name)
        failed = _failed_builds(bdir)
        busy = _locked(lab)
        ids = sorted(set(_installed_tree(lab)) | set(failed))
        for i in ids:
            m = os.path.join(lab.dir, i, MARKER)
            if os.path.isfile(m):
                r = json.loads(read_text(m))
                print('  %-40s installed  %s  %s by %s, etabli %s'
                      % (i, r.get('revision', '?'), r.get('date', '?'), r.get('user', '?'), r.get('code', '?')))
            elif i in failed:
                step = read_text(os.path.join(bdir, i, '.etabli', 'step')).strip()
                if busy:
                    print('  %-40s building?  step %s (an install is running in this label)' % (i, step))
                else:
                    print('  %-40s failed     at step %s: etabli debug %s' % (i, step, i))
            else:
                print('  %-40s partial    (removed and rebuilt by the next install)' % i)
        if not ids:
            print('  no compiler or library')


def _locked(lab):
    """True if an install holds the label's lock."""
    path = os.path.join(lab.dir, '.lock')
    if not os.path.exists(path):
        return False
    with open_text(path, 'a') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
    return False


def _failed_builds(bdir):
    out = []
    if not os.path.isdir(bdir):
        return out
    for dirpath, dirnames, filenames in os.walk(bdir):
        if os.path.isfile(os.path.join(dirpath, '.etabli', 'info.json')):
            out.append(os.path.relpath(dirpath, bdir))
            dirnames[:] = []
        elif os.path.basename(dirpath) in ('src', 'tmp'):
            dirnames[:] = []
    return sorted(out)


def debug(cfg, what, label=None, mode='shell'):
    """Open the debug shell of a failed build kept in [paths] tmp."""
    labels = [label] if label else image.labels_installed(cfg)
    found = []
    for name in labels:
        bdir = os.path.join(cfg.tmp(), 'build', name)
        for i in _failed_builds(bdir):
            if i == what or i.endswith('/' + what.strip('/')):
                found.append((name, i))
    if not found:
        die('no kept build matches %r (see etabli status)' % what)
    if len(found) > 1:
        die('%r matches several builds: %s' % (what, ', '.join('%s:%s' % f for f in found)))
    name, i = found[0]
    cat = Catalogue(cfg)
    lab = image.Label(cfg, name)
    d = os.path.join(cfg.tmp(), 'build', name, i)
    meta = json.loads(read_text(os.path.join(d, '.etabli', 'info.json')))
    step = read_text(os.path.join(d, '.etabli', 'step')).strip()
    comp = _component_from_id(cat, i)
    if lab.native:
        rev, img = None, None
    else:
        rev = image.parse_rev(meta['revision'])
        img = meta['image']
        if not os.path.isfile(img):
            die('the image of this build is gone: %s' % img)
    b = Build(cfg, cat, lab, comp, rev, img)
    if not open_shell(b, step, mode):
        die('could not open the debug shell')
    info('to try again: etabli %s [--resume]' % retry_hint(comp))


def _component_from_id(cat, cid):
    parts = cid.split('/')
    if parts[0] == 'compilers' and len(parts) == 3:
        return cat.compiler(parts[1], parts[2])
    if parts[0] == 'libs' and len(parts) == 4:
        if parts[1] == 'core':
            return cat.core_lib(parts[2], parts[3])
        for cname in cat.compiler_names():
            if parts[1].startswith(cname + '-'):
                comp = cat.compiler(cname, parts[1][len(cname) + 1:])
                for c in cat.libs_of(comp, [parts[2]]):
                    if c.id == cid:
                        return c
    die('unknown component %s' % cid)
