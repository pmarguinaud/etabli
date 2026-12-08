"""Modulefiles: the hierarchy inside the image (Environment Modules 5), and the host module (Modules 3.2).

    <label>/modulefiles/core/<compiler>/<version>          compilers: `module use` their library directory
    <label>/modulefiles/core/<lib>/<version>               core libraries (ucx, mkl)
    <label>/modulefiles/<compiler>-<version>/<lib>/<version>
"""

import os
import re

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


def write(cat, lab, comp):
    prefix = os.path.join(lab.dir, comp.id)
    if comp.kind == 'compiler':
        text = compiler_text(cat, lab, comp, prefix)
    else:
        text = lib_text(lab, comp, prefix)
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
