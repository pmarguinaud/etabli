"""Modulefiles: the hierarchy inside the image (Environment Modules 5), and the host module (Modules 3.2).

    <label>/modulefiles/core/<compiler>/<version>          compilers: `module use` their library directory
    <label>/modulefiles/core/<lib>/<version>               core libraries (ucx, mkl)
    <label>/modulefiles/<compiler>-<version>/<lib>/<version>

The templates are written for Environment Modules 5. For a native label they are adapted to its module command
(native_text): `source-sh` is replaced by what the script changes (Environment Modules < 4.6 and Lmod do not have it),
and for Lmod, `prereq` becomes `depends-on` (Lmod does not load a prereq) and `prepend-path --duplicates` a plain
prepend-path (Lmod moves a path prepended again to the front; it does not know --duplicates).
"""

import os
import re
import subprocess

from . import __version__
from .util import CODE_DIR, die, info, write_text

TEMPLATES = os.path.join(CODE_DIR, 'etabli', 'data', 'modules')


def path(lab, comp):
    return os.path.join(lab.dir, 'modulefiles', comp.module_dir, comp.name, comp.version)


def remove(lab, comp):
    p = path(lab, comp)
    if os.path.lexists(p):
        os.unlink(p)


def _header(comp):
    return '#%%Module1.0\n# %s, written by etabli %s\n\n' % (comp.id, __version__)


def _var(name):
    return name.upper().replace('-', '_')


def compiler_text(cat, lab, comp, prefix):
    tpl = os.path.join(TEMPLATES, comp.name + '.tcl')
    if not os.path.isfile(tpl):
        die('no modulefile template %s for compiler %s' % (tpl, comp.name))
    with open(tpl) as f:
        body = f.read()
    subst = {
        'PREFIX': prefix,
        'NAME': comp.name,
        'VERSION': comp.version,
        'LIBMODULES': os.path.join(lab.dir, 'modulefiles', comp.tag),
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
    s += '# libraries built with this compiler\nmodule use %s\n' % subst['LIBMODULES']
    return s


def lib_text(lab, comp, prefix):
    tpl = os.path.join(TEMPLATES, comp.name + '.tcl')
    s = _header(comp)
    s += 'conflict %s\n' % comp.name
    if comp.compiler:
        s += 'prereq %s\n' % comp.compiler.module
    for r in comp.requires:
        s += 'prereq %s\n' % r.module
    s += '\nset prefix %s\n' % prefix
    v = _var(comp.name)
    s += 'setenv %s_ROOT $prefix\nsetenv %s_DIR $prefix\n' % (v, v)
    if os.path.isfile(tpl):
        with open(tpl) as f:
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
            write(cat, lab, install._component_from_id(cat, cid))
            n += 1
    info('%d modulefile(s) rewritten' % n)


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
    from .runtime import Native
    sep = '\0--etabli--\0'
    cmd = "env -0; printf '\\0--etabli--\\0'; source %s > /dev/null 2>&1; env -0" % ' '.join(
        _sh_quote(a) for a in [script] + list(args))
    p = subprocess.run(['bash', '-c', cmd], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                       env=Native(None).host_env(clean=True))
    out = p.stdout.decode('utf-8', 'replace')
    if sep not in out:
        die('cannot source %s' % script)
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
    lines = ['# what `source-sh bash %s` does, computed when this modulefile was written'
             % ' '.join([script] + list(args))]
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


def native_text(text, kind):
    """Adapt a modulefile written for Environment Modules 5 to the module command of a native label."""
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
        if kind == 'lmod':
            line = re.sub(r'^prereq ', 'depends-on ', line)
            line = line.replace('prepend-path --duplicates ', 'prepend-path ')
        out.append(line)
    return '\n'.join(out)


def write(cat, lab, comp):
    prefix = os.path.join(lab.dir, comp.id)
    if comp.kind == 'compiler':
        text = compiler_text(cat, lab, comp, prefix)
    else:
        text = lib_text(lab, comp, prefix)
    if lab.native:
        text = native_text(text, lab.native_info()['modules']['kind'])
    p = path(lab, comp)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    write_text(p, text, 0o644)
    info('%s: modulefile %s' % (comp.id, p))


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
