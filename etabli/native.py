"""Native labels: compilers and libraries built and used on the host system, without a container.

    etabli native init [--label NAME] [--modules auto|own|INIT]

creates <root>/<label>/native.json. Everything else (compiler add, libs install, status, debug, shell, exec) works on a
native label as on an image label. With [run] home = label (the default) and Apptainer, the "image" is the host's own
system: a skeleton of its root (host_root, built here in <label>/host-root), the host's directories bound on it, so that
only the home differs from the host (runtime.HostRoot). Without Apptainer, or with home = host, the steps and commands run
on the host itself (runtime.Native).

The module command that reads etabli's modulefiles is the host's when it is Lmod or Environment Modules >= 4, otherwise
Environment Modules, built by etabli into <label>/tools/modules/<version> (the modulefiles use Environment Modules 4+
features).

The label name says which system the components were built on (they link against its glibc and libstdc++):
<ID>-<VERSION_ID>-native from /etc/os-release by default, e.g. rhel-8.10-native.
"""

import json
import os
import re
import shutil
import subprocess
import time

from . import image, runtime
from .catalogue import Catalogue
from .util import TEXT, code_version, die, info, open_text, quote, warn, write_text

# Environment Modules built where the host has no usable module command (catalogue: [modules <version>])
MODULES_VERSION = '5.7.0'

# what the recipes use from the host (the image has all of them)
TOOLS = ('bash', 'tar', 'gzip', 'bzip2', 'xz', 'make', 'cmake', 'gcc', 'g++', 'gfortran', 'perl', 'python3', 'm4',
         'patch', 'pkg-config')


def os_release():
    d = {}
    try:
        with open_text('/etc/os-release') as f:
            for line in f:
                m = re.match(r'^(\w+)=(.*)$', line.strip())
                if m:
                    d[m.group(1)] = m.group(2).strip('"\'')
    except OSError:
        pass
    return d


def default_label():
    r = os_release()
    name = '%s-%s-native' % (r.get('ID', 'linux'), r.get('VERSION_ID', 'unknown'))
    return re.sub(r'[^A-Za-z0-9._-]', '_', name)


def _clean_env():
    return runtime.Native(None).host_env(clean=True)


def _output(argv, env=None):
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           env=env if env is not None else _clean_env(), timeout=60, **TEXT)
    except (OSError, subprocess.TimeoutExpired):
        return ''
    return p.stdout.strip()


def module_version(init):
    """('lmod' | 'envmodules', version) of the module command an init script defines, in a clean environment
    like the builds'; None if it does not work."""
    out = _output(['bash', '-c', 'source %s > /dev/null 2>&1; module --version 2>&1' % quote([init])])
    m = re.search(r'Modules based on Lua: Version (\S+)', out)
    if m:
        return 'lmod', m.group(1)
    m = re.search(r'Modules Release (\d+\S*)', out) or re.search(r'VERSION=(\d+\S*)', out)
    if m:
        return 'envmodules', m.group(1)
    return None


def usable(kind, version):
    if kind == 'lmod':
        return True
    try:
        return int(version.split('.')[0]) >= 4
    except ValueError:
        return False


def host_modules():
    """The host's module command if etabli can use it: dict(kind, init, version), or None. Also returns what was
    found and refused, for the message."""
    candidates = []
    if os.environ.get('LMOD_PKG'):
        candidates.append(os.path.join(os.environ['LMOD_PKG'], 'init', 'bash'))
    if os.environ.get('MODULESHOME'):
        candidates.append(os.path.join(os.environ['MODULESHOME'], 'init', 'bash'))
    candidates += ['/usr/share/lmod/lmod/init/bash', '/usr/share/Modules/init/bash', '/usr/share/modules/init/bash',
                   '/opt/lmod/lmod/init/bash']
    refused = []
    seen = set()
    for init in candidates:
        init = os.path.realpath(init)
        if init in seen or not os.path.isfile(init):
            continue
        seen.add(init)
        kv = module_version(init)
        if kv and usable(*kv):
            return {'kind': kv[0], 'init': init, 'version': kv[1]}, refused
        refused.append('%s (%s)' % (init, ' '.join(kv) if kv else 'does not work'))
    return None, refused


def check_tools(own_modules):
    env = _clean_env()
    tools = TOOLS + (('tclsh',) if own_modules else ())
    missing = [t for t in tools if not shutil.which(t, path=env['PATH'])]
    if missing:
        warn('not found on this host (PATH=%s): %s\n  the recipes that use them will fail'
             % (env['PATH'], ' '.join(missing)))
    return missing


def build_modules(cfg, lab, version):
    """Build Environment Modules into <label>/tools/modules/<version>; return its init script for bash."""
    from .install import fetch, make_read_only, remove_tree, stamp_access
    prefix = os.path.join(lab.dir, 'tools', 'modules', version)
    init = os.path.join(prefix, 'init', 'bash')
    if os.path.isfile(os.path.join(prefix, '.etabli.json')):
        info('Environment Modules %s already built in %s' % (version, prefix))
        return init
    entry = Catalogue(cfg).entry('modules', version)
    tarball = fetch(cfg, entry)
    bdir = os.path.join(cfg.tmp(), 'build', lab.name, 'tools', 'modules', version)
    remove_tree(bdir)
    remove_tree(prefix)
    os.makedirs(bdir)
    log = os.path.join(bdir, 'log')
    script = '\n'.join([
        'set -e -x',
        'cd %s' % quote([bdir]),
        'tar -xf %s' % quote([tarball]),
        'cd modules-%s' % version,
        # no documentation (it needs Sphinx), no example modulefiles, no default modulepath, no compiled Tcl extension
        './configure --prefix=%s --disable-libtclenvmodules --disable-example-modulefiles --disable-doc-install '
        '--with-modulepath= --with-tclsh=$(command -v tclsh)' % quote([prefix]),
        'make -j4',
        'make install',
    ])
    info('building Environment Modules %s into %s (log: %s)' % (version, prefix, log))
    with open_text(log, 'w') as f:
        rc = subprocess.call(['bash', '-c', script], stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             env=_clean_env())
    if rc != 0:
        die('the build of Environment Modules failed; see %s' % log)
    kv = module_version(init)
    if not kv or kv[0] != 'envmodules':
        die('Environment Modules was built in %s, but `module --version` does not work' % prefix)
    shutil.copyfile(log, os.path.join(prefix, '.etabli.log'))
    write_text(os.path.join(prefix, '.etabli.json'), json.dumps({
        'component': 'tools/modules/%s' % version, 'url': entry.url,
        'sha256': getattr(entry, 'checked_sha256', entry.sha256), 'code': code_version(),
        'user': os.environ.get('USER', ''), 'date': time.strftime('%Y-%m-%dT%H:%M:%S')}, indent=1) + '\n')
    stamp_access(prefix)
    make_read_only(prefix)
    remove_tree(bdir)
    return init


def init(cfg, label=None, modules='auto', force=False):
    name = label or default_label()
    if not re.match(r'^[A-Za-z0-9][A-Za-z0-9._-]*$', name):
        die('not a valid label name: %r' % name)
    lab = image.Label(cfg, name)
    if os.path.isdir(lab.images):
        die('%s is an image label' % name)
    if lab.native and not force:
        n = lab.native_info()
        info('%s is already a native label (module command: %s %s, %s); --force to choose the module command again'
             % (name, n['modules']['kind'], n['modules'].get('version', ''), n['modules']['init']))
        return
    os.makedirs(lab.dir, exist_ok=True)
    with lab.lock():
        if modules == 'auto':
            found, refused = host_modules()
            for r in refused:
                info('module command of the host not used: %s' % r)
            modules = 'own' if found is None else found['init']
        if modules == 'own':
            check_tools(True)
            init_script = build_modules(cfg, lab, MODULES_VERSION)
            mod = {'kind': 'etabli', 'init': init_script, 'version': MODULES_VERSION}
        else:
            check_tools(False)
            if not os.path.isfile(modules):
                die('--modules: no such file %s (the bash init script of a module command)' % modules)
            kv = module_version(modules)
            if not kv:
                die('%s does not define a working module command (in a clean environment)' % modules)
            if not usable(*kv):
                die('%s is %s %s: etabli needs Lmod or Environment Modules >= 4 (or --modules own)' % ((modules,) + kv))
            mod = {'kind': kv[0], 'init': os.path.realpath(modules), 'version': kv[1]}
        r = os_release()
        rec = {
            'label': name,
            'os': {'id': r.get('ID', ''), 'version': r.get('VERSION_ID', ''), 'pretty': r.get('PRETTY_NAME', '')},
            'glibc': _output(['ldd', '--version']).splitlines()[0] if _output(['ldd', '--version']) else '',
            'gcc': _output(['gcc', '-dumpfullversion']),
            # clang-based drivers (icx, amdclang) take the newest /usr/lib/gcc/<triple>/<N>, which may lack the C++
            # headers: the recipes pin them to the gcc of the host (ETABLI_GCC_INSTALL_DIR)
            'gcc_install_dir': os.path.dirname(_output(['gcc', '-print-libgcc-file-name'])),
            'modules': mod,
            'host': os.uname()[1],
            'code': code_version(),
            'user': os.environ.get('USER', ''),
            'date': time.strftime('%Y-%m-%dT%H:%M:%S'),
        }
        write_text(lab.native_file, json.dumps(rec, indent=1) + '\n')
        rt = runtime.for_label(cfg, lab)
        if isinstance(rt, runtime.HostRoot):
            sif, _ = host_root(rt, [os.path.join(lab.dir, 'host-root')])
            info('skeleton of the host\'s root for Apptainer: %s' % sif)
    info('native label %s in %s' % (name, lab.dir))
    info('module command: %s %s (%s)' % (mod['kind'], mod['version'], mod['init']))
    info('next: etabli compiler add ... --label %s' % name)


# entries of the host's root that the runtime provides, or that are not bound
_ROOT_SKIP = ('proc', 'sys', 'dev', 'tmp', 'home', 'root', 'lost+found', 'boot')
# files the runtime looks for in the image before the host's /etc is bound over it
_ROOT_FILES = ('etc/localtime', 'etc/hosts', 'etc/resolv.conf', 'etc/passwd', 'etc/group')


def root_layout(top='/'):
    """The host's root: (directories to bind, {link: target})."""
    dirs, links = [], {}
    for n in sorted(os.listdir(top)):
        p = os.path.join(top, n)
        if os.path.islink(p):
            if n != 'home':
                links[n] = os.readlink(p)
        elif os.path.isdir(p) and n not in _ROOT_SKIP:
            dirs.append(n)
    return dirs, links


def host_root(rt, caches, top='/'):
    """A skeleton of the host's root for Apptainer (which refuses / as a container): an empty directory for each
    directory of the root, its links (/bin -> usr/bin, the site's /perm -> ...), a real /home (at ECMWF a link into
    /etc, which hides what is bound there). Built once per layout, in the first writable directory of caches (the
    label's, then the user's): (image path, binds of the host's directories)."""
    import fcntl
    import hashlib
    dirs, links = root_layout(top)
    key = hashlib.sha1(json.dumps([dirs, links], sort_keys=True).encode()).hexdigest()[:12]
    name = 'host-root-%s.sif' % key
    system = ['/%s' % d for d in dirs]
    for cache in caches:
        if os.path.isfile(os.path.join(cache, name)):
            return os.path.join(cache, name), system
    for cache in caches:
        try:
            if not os.path.isdir(cache):
                os.makedirs(cache, 0o755)
        except OSError:
            continue
        if os.access(cache, os.W_OK):
            break
    else:
        die('cannot build the skeleton of the host\'s root: none of %s is writable' % ', '.join(caches))
    sif = os.path.join(cache, name)
    with open_text(os.path.join(cache, '.lock'), 'w') as lock:
        # the ranks of a job may all start here
        fcntl.flock(lock, fcntl.LOCK_EX)
        if os.path.isfile(sif):
            return sif, system
        sk = os.path.join(cache, 'host-root-%s.%d' % (key, os.getpid()))
        os.makedirs(sk)
        try:
            for d in dirs + list(_ROOT_SKIP) + ['var/tmp']:
                if d != 'lost+found':
                    os.makedirs(os.path.join(sk, d), exist_ok=True)
            for n, t in links.items():
                os.symlink(t, os.path.join(sk, n))
            for f in _ROOT_FILES:
                open_text(os.path.join(sk, f), 'a').close()
            tmp = sif + '.%d' % os.getpid()
            try:
                p = subprocess.run([rt.command, 'build', '--force', tmp, sk], stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, **TEXT)
            except OSError as e:
                die('cannot build %s: %s' % (sif, e))
            if p.returncode != 0:
                die('cannot build %s:\n%s' % (sif, p.stdout))
            os.chmod(tmp, 0o644)
            os.rename(tmp, sif)
        finally:
            shutil.rmtree(sk, ignore_errors=True)
    return sif, system
