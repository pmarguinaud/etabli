"""Modulefiles: the hierarchy inside the image (Environment Modules 5), and the host module (Modules 3.2).

    <label>/modulefiles/core/<compiler>/<version>          compilers: `module use` their library directory
    <label>/modulefiles/core/<lib>/<version>               core libraries (ucx, mkl)
    <label>/modulefiles/<compiler>-<version>/<lib>/<version>

The templates are written for Environment Modules 5. For a native label they are adapted to its module command
(native_text): `source-sh` is replaced by what the script changes (Environment Modules < 4.6 and Lmod do not have it),
and for Lmod, `prereq name/version` becomes `depends-on` (Lmod does not load a prereq), `prepend-path --duplicates` a plain
prepend-path (Lmod moves a path prepended again to the front; it does not know --duplicates), and `source` of a modulefile
the changes loading it makes (module_source_text).
"""

import os
import re
import shutil
import subprocess
import tempfile

from . import __version__
from .util import CODE_DIR, TEXT, Die, die, info, open_text, warn, write_text

TEMPLATES = os.path.join(CODE_DIR, 'etabli', 'data', 'modules')


def path(lab, comp):
    return os.path.join(lab.dir, 'modulefiles', comp.module_dir, comp.name, comp.version)


def remove(lab, comp, cat=None):
    p = path(lab, comp)
    if os.path.lexists(p):
        os.unlink(p)
    if (cat is not None) and (comp.kind == 'compiler'):
        write_aliases(cat, lab, comp.name)


def write_aliases(cat, lab, name):
    """modulefiles/core/<name>/.modulerc: the aliases of the versions of compiler name whose modulefile is there
    (module-alias nvhpc/26.11-cuda12.9 nvhpc/26.11), of those of its variants that have one too
    (module-alias nvhpc/26.11-cuda13.4-hpcx2.50 nvhpc/26.11-cuda13.4), and the newest of these versions as the default when there are
    variants (else `module load nvhpc` could take nvhpc/26.11-cuda13.4), read by Environment Modules and Lmod."""
    from .util import Die
    d = os.path.join(lab.dir, 'modulefiles', 'core', name)
    rc = os.path.join(d, '.modulerc')
    lines = []
    bases, variants = [], False
    for v in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if v.startswith('.'):
            continue
        try:
            e = cat.entry(name, v)
        except Die:
            # a variant of a version whose install has not been looked at yet
            base = v.split('-')[0]
            try:
                discover_variants(lab, cat.entry(name, base))
                e = cat.entry(name, v)
            except Die:
                continue
        if e.base or (e.version != v):
            variants = True
            continue
        discover_variants(lab, e)
        bases.append(v)
        for a in e.aliases:
            target = v + (('-' + e.alias_targets[a]) if e.alias_targets[a] else '')
            if os.path.isfile(os.path.join(d, target)):
                lines.append('module-alias %s/%s-%s %s/%s' % (name, v, a, name, target))
    if bases and variants:
        newest = sorted(bases, key=lambda v: [int(x) if x.isdigit() else x for x in re.split(r'[.-]', v)])[-1]
        lines.append('module-version %s/%s default' % (name, newest))
    if lines:
        write_text(rc, '#%%Module1.0\n# aliases of %s, written by etabli %s\n%s\n' % (name, __version__, '\n'.join(lines)),
                   0o644)
    elif os.path.lexists(rc):
        os.unlink(rc)


def _header(comp):
    what = comp.id + ((', variant %s' % comp.module) if comp.entry.base else '')
    return '#%%Module1.0\n# %s, written by etabli %s\n\n' % (what, __version__)


def _var(name):
    return name.upper().replace('-', '_')


# libraries that take every <NAME>_* variable for a setting of their own: no <NAME>_ROOT/<NAME>_DIR (UCX warns at each
# run about variables it does not know); pkg-config --variable=prefix <name> gives their prefix
NO_ROOT_VARS = ('ucx',)


def compiler_text(cat, lab, comp, prefix, extra=''):
    tpl = os.path.join(TEMPLATES, comp.name + '.tcl')
    if not os.path.isfile(tpl):
        die('no modulefile template %s for compiler %s' % (tpl, comp.name))
    with open_text(tpl) as f:
        body = f.read()
    subst = {
        'PREFIX': prefix,
        'NAME': comp.name,
        'VERSION': comp.install_version,
        'LIBMODULES': os.path.join(lab.dir, 'modulefiles', comp.libs_tag),
    }
    for k, v in comp.entry.values.items():
        subst.setdefault(k.upper(), v)
    for k, v in subst.items():
        body = body.replace('@%s@' % k, v)
    m = re.search(r'@[A-Z_]+@', body)
    if m:
        die('%s: no value for %s (add it to the catalogue entry of %s)' % (tpl, m.group(0), comp.module))
    s = _header(comp)
    s += 'conflict %s\n' % ' '.join(cat.compiler_names())
    s += 'setenv ETABLI_COMPILER %s\n\n' % comp.module
    s += body.rstrip() + '\n\n'
    if extra:
        s += extra.rstrip() + '\n\n'
    s += '# libraries built with this compiler\nmodule use %s\n' % subst['LIBMODULES']
    return s


# --- variants found in an installed compiler -----------------------------------------

def _version_key(v):
    return [int(x) if x.isdigit() else x for x in re.split(r'[.-]', v)]


def _nvhpc_found(prefix, entry):
    """The (CUDA, HPC-X) pairs of the SDK's modulefiles nvhpc-hpcx[-<hpcx>]-cuda<major>, as variants and aliases:
    the pair of the compiler's own module (catalogue: cuda, sdk_module) is nvhpc/<version>, with aliases -cuda<cuda>
    and -cuda<cuda>-hpcx<hpcx>; for each other CUDA, the newest HPC-X is -cuda<cuda> (alias -cuda<cuda>-hpcx<hpcx>),
    the others -cuda<cuda>-hpcx<hpcx>. (The -openmpi4/-openmpi5 modulefiles only choose an Open MPI of the newest
    HPC-X: left out.)"""
    version = entry.base or entry.version
    mf = os.path.join(prefix, 'modulefiles')
    sdk = os.path.join(prefix, 'Linux_x86_64', version)
    pairs = []
    for d in sorted(os.listdir(mf)) if os.path.isdir(mf) else []:
        f = os.path.join(mf, d, version)
        if (not re.match(r'^nvhpc-hpcx(-[0-9][0-9.]*)?-cuda[0-9]+$', d)) or not os.path.isfile(f):
            continue
        with open_text(f) as fh:
            text = fh.read()
        cuda = re.search(r'^set cudaver ([0-9][0-9.]*)\s*$', text, re.M)
        hpcx = re.search(r'^set hpcxmoddir \$nvcommdir/hpcx/(\S+)/modulefiles\s*$', text, re.M)
        if not (cuda and hpcx):
            continue
        cuda = cuda.group(1)
        h = os.path.basename(os.path.realpath(os.path.join(sdk, 'comm_libs', cuda, 'hpcx', hpcx.group(1))))
        m = re.match(r'^hpcx-([0-9][0-9.]*)$', h)
        if m:
            pairs.append((cuda, m.group(1), d))
    own = (entry.values.get('cuda'), entry.values.get('sdk_module'))
    newest = {}
    for cuda, h, d in pairs:
        if (cuda not in newest) or (_version_key(h) > _version_key(newest[cuda])):
            newest[cuda] = h
    variants, aliases = [], []
    for cuda, h, d in sorted(pairs, key=lambda p: ((p[0], p[2]) != own, _version_key(p[0]), _version_key(p[1]))):
        name, full = 'cuda%s' % cuda, 'cuda%s-hpcx%s' % (cuda, h)
        if (cuda, d) == own:
            aliases += ([(name, '')] if h == newest[cuda] else []) + [(full, '')]
        elif h == newest[cuda]:
            variants.append((name, {'cuda': cuda, 'sdk_module': d}))
            aliases.append((full, name))
        else:
            variants.append((full, {'cuda': cuda, 'sdk_module': d}))
    return variants, aliases


FOUND = {'nvhpc': _nvhpc_found}


def discover_variants(lab, entry):
    """For a compiler with variants = auto: add the variants and aliases its install has (once)."""
    if entry.discovered or (not entry.auto_variants) or (entry.name not in FOUND) or entry.base:
        return
    prefix = os.path.join(lab.dir, 'compilers', entry.name, entry.version)
    if not os.path.isdir(prefix):
        return
    entry.discovered = True
    entry.add_found(*FOUND[entry.name](prefix, entry))


# --- host compiler of nvcc ----------------------------------------------------------

# the first host compiler nvcc accepts: g++, then the g++-<N> of PATH from the newest. A plain main, which includes
# CUDA's headers, libstdc++'s and glibc's: nvcc refuses a gcc too new for it, and some headers do not parse with it
_CCBIN_PROBE = r'''cd "$1" || exit 2
printf 'int main () { return 0; }\n' > probe.cu
for cxx in g++ $( { compgen -c g++- | grep -E '^g\+\+-[0-9]+$' | sort -t- -k2 -n -r -u; } 2> /dev/null )
do
  if "$2" -ccbin "$cxx" -c probe.cu -o probe.o > /dev/null 2>&1
  then
    echo "$cxx"
    exit 0
  fi
done
exit 1
'''

_ccbin_found = {}


def nvcc_host_compiler(lab, nvcc):
    """The host compiler nvcc accepts on the label's system (its current image, or the host for a native label): g++,
    another g++-<N>, or None (none, nvcc missing, or no image). Asked once per label, revision and nvcc."""
    from . import runtime
    if not (os.path.isfile(nvcc) and os.access(nvcc, os.X_OK)):
        return None
    rev = None if lab.native else lab.current()
    if (rev is None) and not lab.native:
        warn('label %s has no current image: nvcc not asked for its host compiler' % lab.name)
        return None
    key = (lab.dir, rev, nvcc)
    if key not in _ccbin_found:
        cfg = lab.cfg
        os.makedirs(cfg.tmp(), exist_ok=True)
        d = tempfile.mkdtemp(prefix='etabli-nvcc-', dir=cfg.tmp())
        try:
            inner = ['bash', '-c', _CCBIN_PROBE, 'probe', d, nvcc]
            if lab.native:
                argv, env = inner, None
            else:
                rt = runtime.for_label(cfg, lab)
                argv = rt.exec_argv(lab.path(rev), inner, binds=[cfg.root(), cfg.tmp()], pwd=d, cleanenv=True)
                env = rt.host_env(clean=True)
            p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                               env=env, **TEXT)
            out = p.stdout.strip().split('\n')[-1] if p.returncode == 0 else ''
            _ccbin_found[key] = out if re.match(r'^g\+\+(-[0-9]+)?$', out) else None
        finally:
            shutil.rmtree(d, ignore_errors=True)
        if _ccbin_found[key] is None:
            warn('%s: %s accepts no host compiler (g++, g++-<N>) on this system' % (lab.name, nvcc))
    return _ccbin_found[key]


def _nvhpc_extra(lab, comp, prefix):
    """NVCC_CCBIN when nvcc of the module's CUDA does not accept the system's g++ but a g++-<N> (CUDA 12 refuses
    gcc > 14: Ubuntu 26.04). Catalogue key nvcc_ccbin: auto (default: asks nvcc), none, or the compiler to set."""
    cuda = comp.entry.values.get('cuda', '')
    setting = comp.entry.values.get('nvcc_ccbin', 'auto').strip() or 'auto'
    if (setting == 'none') or not cuda:
        return ''
    if setting == 'auto':
        version = comp.entry.base or comp.entry.version
        cxx = nvcc_host_compiler(lab, os.path.join(prefix, 'Linux_x86_64', version, 'cuda', cuda, 'bin', 'nvcc'))
        if cxx in (None, 'g++'):
            return ''
        why = 'nvcc of CUDA %s does not accept g++ on this system, but %s' % (cuda, cxx)
    else:
        cxx, why = setting, 'catalogue: nvcc_ccbin = %s' % setting
    return ('# host compiler of nvcc (-ccbin and CMAKE_CUDA_HOST_COMPILER take precedence): %s\n'
            'setenv NVCC_CCBIN %s' % (why, cxx))


EXTRA = {'nvhpc': _nvhpc_extra}


def _tcl_paths(text):
    """The paths a compiler modulefile uses, with its `set` variables resolved: those of source, setenv and
    prepend-path that start with a variable or /."""
    tvars = {}
    out = []
    for line in text.split('\n'):
        words = line.split()
        if (len(words) == 3) and (words[0] == 'set'):
            tvars[words[1]] = re.sub(r'\$(\w+)', lambda m: tvars.get(m.group(1), m.group(0)), words[2])
            continue
        if (len(words) < 2) or (words[0] not in ('source', 'setenv', 'prepend-path')):
            continue
        w = re.sub(r'\$(\w+)', lambda m: tvars.get(m.group(1), m.group(0)), words[-1])
        if w.startswith('/') and '$' not in w:
            out.append(w)
    return out


def missing_paths(cat, lab, comp):
    """For a compiler variant: the paths of its modulefile that are not in the installed compiler (a CUDA that this
    version of the SDK does not have)."""
    text = compiler_text(cat, lab, comp, os.path.join(lab.dir, comp.id))
    return [p for p in _tcl_paths(text) if (os.path.join(lab.dir, comp.id) in p) and not os.path.exists(p)]


def lib_text(lab, comp, prefix):
    tpl = os.path.join(TEMPLATES, comp.name + '.tcl')
    s = _header(comp)
    s += 'conflict %s\n' % comp.name
    if comp.compiler:
        # any module of the compiler: its own, or a variant (they only see these libraries when one of them is loaded)
        s += 'prereq %s\n' % comp.compiler.name
    for r in comp.requires:
        s += 'prereq %s\n' % r.module
    s += '\nset prefix %s\n' % prefix
    if comp.name not in NO_ROOT_VARS:
        v = _var(comp.name)
        s += 'setenv %s_ROOT $prefix\nsetenv %s_DIR $prefix\n' % (v, v)
    if os.path.isfile(tpl):
        with open_text(tpl) as f:
            s += f.read().replace('@PREFIX@', prefix).replace('@VERSION@', comp.version).rstrip() + '\n'
        return s

    def has(*rel):
        return os.path.isdir(os.path.join(prefix, *rel))

    if has('bin'):
        s += 'prepend-path PATH $prefix/bin\n'
    for lib in ('lib', 'lib64'):
        if has(lib):
            s += 'prepend-path LD_LIBRARY_PATH $prefix/%s\n' % lib
            s += 'append-path --delim " " ETABLI_LDFLAGS -Wl,-rpath,$prefix/%s\n' % lib
            if has(lib, 'pkgconfig'):
                s += 'prepend-path PKG_CONFIG_PATH $prefix/%s/pkgconfig\n' % lib
    if has('share', 'pkgconfig'):
        s += 'prepend-path PKG_CONFIG_PATH $prefix/share/pkgconfig\n'
    if has('share', 'man'):
        s += 'prepend-path MANPATH $prefix/share/man\n'
    s += 'prepend-path CMAKE_PREFIX_PATH $prefix\n'
    return s


def refresh(cfg, cat, label=None):
    """Rewrite the modulefiles of every installed component (e.g. after a code upgrade)."""
    from . import image, install
    labels = [label] if label else image.labels_installed(cfg)
    n = 0
    for name in labels:
        lab = image.Label(cfg, name)
        for cid in install._installed_tree(lab):
            if not os.path.isfile(os.path.join(lab.dir, cid, install.MARKER)):
                continue
            try:
                comp = install._component_from_id(cat, cid)
            except Die as e:
                warn('%s: %s' % (lab.name, e))
                continue
            write(cat, lab, comp)
            n += 1
            if comp.kind == 'compiler':
                kept = set()
                for v in install.usable_variants(cat, lab, comp):
                    write(cat, lab, v)
                    kept.add(v.version)
                    n += 1
                if remove_old_variants(lab, comp, kept):
                    write_aliases(cat, lab, comp.name)
    info('%d modulefile(s) rewritten' % n)


def remove_old_variants(lab, comp, kept):
    """Remove the modulefiles that etabli wrote for variants of compiler comp that are not in kept (renamed, or no
    longer in the catalogue); True if any."""
    d = os.path.dirname(path(lab, comp))
    done = False
    for v in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        p = os.path.join(d, v)
        if (not v.startswith(comp.version + '-')) or (v in kept) or not os.path.isfile(p):
            continue
        with open_text(p) as f:
            head = f.read(512)
        if not re.search(r'^# %s, variant \S+, written by etabli ' % re.escape(comp.id), head, re.M):
            continue
        os.unlink(p)
        info('%s: modulefile %s removed (no variant %s in the catalogue)' % (comp.id, p, v))
        done = True
    return done


# --- native labels ----------------------------------------------------------------

# variables that are lists of paths: prepended to, not set, when a script creates them
_PATHLIKE = re.compile(r'(PATH|_PATHS?|^OCL_ICD_FILENAMES)$')
# variables bash sets by itself
_IGNORED = ('_', 'PWD', 'OLDPWD', 'SHLVL', 'BASHOPTS', 'SHELLOPTS', 'BASH_VERSINFO', 'BASH_ARGC', 'BASH_ARGV',
            'BASH_LINENO', 'BASH_SOURCE', 'BASH_EXECUTION_STRING')


def _tcl_word(v):
    if not v:
        return '{}'
    if re.match(r'^[A-Za-z0-9_./:,=+@%-]+$', v):
        return v
    if '{' not in v and '}' not in v and not v.endswith('\\'):
        return '{%s}' % v
    return '"%s"' % re.sub(r'([\\"$\[\]])', r'\\\1', v)


def _env_of(script, args=()):
    """The environment of a clean bash before and after sourcing script with args: (before, after)."""
    return _env_around('', 'source %s' % ' '.join(_sh_quote(a) for a in [script] + list(args)), script)


def _env_around(prelude, action, what):
    """The environment of a clean bash, after prelude, before and after action: (before, after)."""
    from .runtime import Native
    sep = '\0--etabli--\0'
    cmd = "%s\nenv -0; printf '\\0--etabli--\\0'; { %s; } > /dev/null 2>&1 || exit 3; env -0" % (prelude, action)
    p = subprocess.run(['bash', '-c', cmd], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                       env=Native(None).host_env(clean=True))
    out = p.stdout.decode('utf-8', 'replace')
    if (sep not in out) or (p.returncode == 3):
        die('cannot evaluate %s' % what)
    a, b = out.split(sep, 1)

    def parse(t):
        d = {}
        for item in t.split('\0'):
            if '=' in item:
                k, v = item.split('=', 1)
                d[k] = v
        return d
    return parse(a), parse(b)


def _sh_quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


def source_sh_text(script, args=()):
    """Modulefile commands doing what sourcing script (bash) with args does to the environment."""
    if not os.path.isfile(script):
        die('source-sh: no such script %s' % script)
    before, after = _env_of(script, args)
    return _diff_text('# what `source-sh bash %s` does, computed when this modulefile was written'
                      % ' '.join([script] + list(args)), before, after)


# variables the module command keeps for itself
_MODULE_STATE = re.compile(r'^(_ModuleTable\d*_|__LMOD_|LMOD_|__MODULES_|_LMFILES_$|LOADEDMODULES$|MODULEPATH$)')


def module_source_text(path, init):
    """Modulefile commands doing what loading the modulefile path does to the environment, with the module command
    initialised by init. For Lmod, instead of `source path`: if path loads other modules from directories it adds
    with `module use`, Lmod does not find them when it looks modules up in its cache (LMOD_CACHED_LOADS=yes, ECMWF)."""
    if not os.path.isfile(path):
        die('source: no such modulefile %s' % path)
    d = tempfile.mkdtemp(prefix='etabli-module-')
    try:
        os.mkdir(os.path.join(d, 'etabli-source'))
        with open_text(os.path.join(d, 'etabli-source', '1'), 'w') as f:
            f.write('#%%Module\nsource %s\n' % _tcl_word(path))
        prelude = 'source %s > /dev/null 2>&1; export LMOD_CACHED_LOADS=no; unset MODULEPATH; module use %s' % (
            _sh_quote(init), _sh_quote(d))
        before, after = _env_around(prelude, 'module load etabli-source/1 && module is-loaded etabli-source/1',
                                    'modulefile %s' % path)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    for env in (before, after):
        for k in list(env):
            if _MODULE_STATE.search(k):
                del env[k]
    return _diff_text('# what loading %s does, computed when this modulefile was written' % path, before, after)


def _diff_text(comment, before, after):
    """Modulefile commands taking the environment from before to after."""
    lines = [comment]
    for k in sorted(set(before) | set(after)):
        if k in _IGNORED or k.startswith('BASH_FUNC_'):
            continue
        old, new = before.get(k), after.get(k)
        if old == new:
            continue
        if new is None:
            lines.append('unsetenv %s' % k)
        elif old and new.endswith(':' + old):
            lines.append('prepend-path %s %s' % (k, _tcl_word(new[:-len(old) - 1])))
        elif old and new.startswith(old + ':'):
            lines.append('append-path %s %s' % (k, _tcl_word(new[len(old) + 1:])))
        elif not old and _PATHLIKE.search(k):
            lines.append('prepend-path %s %s' % (k, _tcl_word(new.strip(':'))))
        else:
            lines.append('setenv %s %s' % (k, _tcl_word(new)))
    return '\n'.join(lines)


def native_text(text, kind, init=None):
    """Adapt a modulefile written for Environment Modules 5 to the module command of a native label (kind, initialised
    by init)."""
    prefix = None
    out = []
    for line in text.split('\n'):
        m = re.match(r'^set prefix (\S+)\s*$', line)
        if m:
            prefix = m.group(1)
        m = re.match(r'^source-sh bash (\S+)((?: \S+)*)\s*$', line)
        if m:
            script, args = [x.replace('$prefix', prefix or '$prefix') for x in m.groups()]
            if '$' in script + args:
                die('source-sh: cannot resolve %s' % line)
            out.append(source_sh_text(script, args.split()))
            continue
        m = re.match(r'^source (\S+)\s*$', line)
        if m and (kind == 'lmod'):
            path = m.group(1).replace('$prefix', prefix or '$prefix')
            if '$' in path:
                die('source: cannot resolve %s' % line)
            out.append(module_source_text(path, init))
            continue
        if kind == 'lmod':
            # only for name/version: with a name alone (the compiler, any variant), Lmod 8.6 says at each load that the
            # module is not loaded, although it is; and there is nothing to load, the compiler's module makes this one seen
            line = re.sub(r'^prereq (?=\S+/)', 'depends-on ', line)
            line = line.replace('prepend-path --duplicates ', 'prepend-path ')
        out.append(line)
    return '\n'.join(out)


def write(cat, lab, comp):
    prefix = os.path.join(lab.dir, comp.id)
    if comp.kind == 'compiler':
        extra = EXTRA[comp.name](lab, comp, prefix) if comp.name in EXTRA else ''
        text = compiler_text(cat, lab, comp, prefix, extra)
    else:
        text = lib_text(lab, comp, prefix)
    if lab.native:
        text = native_text(text, lab.native_info()['modules']['kind'], lab.modules_init())
    p = path(lab, comp)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    write_text(p, text, 0o644)
    if comp.kind == 'compiler':
        write_aliases(cat, lab, comp.name)
    info('%s: modulefile %s' % (comp.id + ((' (%s)' % comp.module) if comp.entry.base else ''), p))


# --- host module ------------------------------------------------------------------

def host_text(cfg):
    s = '#%Module1.0\n'
    s += '# etabli %s on the host: puts the etabli command in PATH (Environment Modules 3.2 syntax)\n\n' % __version__
    s += 'module-whatis "etabli %s: compilers and libraries in a container image"\n' % __version__
    s += 'conflict     etabli\n'
    s += 'prepend-path PATH %s\n' % os.path.join(CODE_DIR, 'bin')
    s += 'setenv       ETABLI_SITE %s\n' % cfg.site
    return s


def write_host(cfg, dest=None):
    """Write the host modulefile; return its path."""
    p = dest or os.path.join(cfg.root(), 'modulefiles-host', 'etabli', __version__)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    write_text(p, host_text(cfg), 0o644)
    return p
