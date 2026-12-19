"""Command line: etabli [--site SITE] <command> ..."""

import argparse
import os
import sys

from . import __version__
from .util import Die, code_version


def _cmd_config(cfg, a):
    print(cfg.dump())


def _cmd_image_build(cfg, a):
    from . import image
    add = [p for x in (a.add or []) for p in x.replace(',', ' ').split()]
    image.build(cfg, parent=a.from_, add=add, output=a.output, dry_run=a.dry_run)


def _cmd_image_install(cfg, a):
    from . import image
    image.install(cfg, a.image)


def _refresh_label_modules(cfg, name):
    # the modulefiles may depend on the image (nvhpc: NVCC_CCBIN, the g++ that nvcc accepts)
    from . import image, modules
    from .catalogue import Catalogue
    if os.path.isdir(os.path.join(cfg.root(), name, 'modulefiles')):
        modules.refresh(cfg, Catalogue(cfg), name)


def _cmd_image_upgrade(cfg, a):
    from . import image
    name = image.upgrade(cfg, a.image)
    _refresh_label_modules(cfg, name)


def _cmd_image_list(cfg, a):
    from . import image
    image.list_images(cfg)


def _cmd_image_rollback(cfg, a):
    from . import image
    image.rollback(cfg, a.label, a.revision)
    _refresh_label_modules(cfg, a.label)


def _cmd_shell(cfg, a):
    from . import run
    return run.shell(cfg, a.label, a.revision, a.bind or [], a.print_)


def _cmd_exec(cfg, a):
    from . import run
    argv = a.command
    if argv and argv[0] == '--':
        argv = argv[1:]
    return run.exec_(cfg, argv, a.label, a.revision, a.bind or [], a.print_)


def _cmd_compiler_add(cfg, a):
    from . import install
    install.compiler_add(cfg, a.name, a.version, a.label, not a.no_libs, a.on_failure, a.verbose, a.resume)


def _cmd_libs_install(cfg, a):
    from . import install
    only = [n for x in (a.only or []) for n in x.replace(',', ' ').split()]
    install.libs_install(cfg, a.spec, only, a.label, a.on_failure, a.verbose, a.resume)


def _cmd_status(cfg, a):
    from . import install
    install.status(cfg, a.label)


def _cmd_debug(cfg, a):
    from . import install
    install.debug(cfg, a.component, a.label, 'xterm' if a.xterm else 'shell')


def _cmd_catalogue(cfg, a):
    from .catalogue import Catalogue
    cat = Catalogue(cfg)
    for f in cat.files:
        print('# %s' % f)
    def variants(vs, als):
        return (('  [variants: %s]' % ' '.join(vs)) if vs else '') + (('  [aliases: %s]' % ' '.join(als)) if als else '')
    rows = [(e.kind, e.scope, n, v, e.libs, e.requires,
             ('' if e.sha256 else '  [no sha256]') + variants(e.variants, e.values.get('aliases', '').split()))
            for (n, v), e in cat.entries.items()]
    for n, d in cat.templates().items():
        rows.append((d.get('kind', ''), d.get('scope', 'compiler'), n, '*', d.get('libs', '').split(),
                     d.get('requires', '').split(), '  [any version: %s]%s' % (d.get('url') or d['index'].rstrip('/') + '/' + d['pattern'],
                                                                         variants(d.get('variants', '').split(),
                                                                                  d.get('aliases', '').split()))))
    for kind, scope, n, v, libs, requires, note in sorted(rows, key=lambda r: (r[0] != 'compiler', r[2], r[3])):
        what = kind if kind in ('compiler', 'tool') else '%s lib' % scope
        extra = ('libs: ' + ' '.join(libs)) if libs else (('requires: ' + ' '.join(requires)) if requires else '')
        print('%-16s %-10s %-13s %s%s' % (n, v, what, extra, note))


def _cmd_native_init(cfg, a):
    from . import native
    native.init(cfg, a.label, a.modules, a.force)


def _cmd_modules_refresh(cfg, a):
    from . import modules
    from .catalogue import Catalogue
    modules.refresh(cfg, Catalogue(cfg), a.label)


def _cmd_host_module(cfg, a):
    from . import modules
    if a.print_:
        sys.stdout.write(modules.host_text(cfg))
        return
    p = modules.write_host(cfg, a.output)
    print(p)


def _build_options(p):
    p.add_argument('--label', help='label (default: ETABLI_LABEL, [run] label, or the only one installed)')
    p.add_argument('--on-failure', choices=('ask', 'shell', 'xterm', 'abort'),
                   help='when a build step fails (default: [build] on_failure, normally ask: '
                        'a shell if the terminal is interactive, else abort)')
    p.add_argument('--resume', action='store_true',
                   help='restart a failed component at the step that failed, in its kept build directory')
    p.add_argument('--verbose', '-v', action='store_true', help='show the build output (always in the log)')


def _run_options(p):
    p.add_argument('--label', help='label (default: ETABLI_LABEL, [run] label, or the only one installed)')
    p.add_argument('--revision', metavar='rN', help='image revision (default: current)')
    p.add_argument('--bind', action='append', metavar='SRC[:DEST[:ro]]',
                   help='extra directory to bind (repeatable); see also ETABLI_BINDS')
    p.add_argument('--print', dest='print_', action='store_true',
                   help='print the runtime command instead of running it')


def parser():
    p = argparse.ArgumentParser(prog='etabli',
                                description='Compiler and library stacks, in container images or on the host.')
    p.add_argument('--site', help='site configuration (default: ETABLI_SITE, or from the host name)')
    p.add_argument('--version', action='version', version='etabli ' + __version__)
    sub = p.add_subparsers(dest='command', metavar='command')

    s = sub.add_parser('config', help='print the resolved configuration')
    s.set_defaults(func=_cmd_config)

    img = sub.add_parser('image', help='build, install, upgrade images')
    isub = img.add_subparsers(dest='image_command', metavar='action')

    s = isub.add_parser('build', help='build r1 of a new label, or rN+1 from rN (--from)')
    s.add_argument('--from', dest='from_', metavar='PARENT.sif',
                   help='build an upgrade of this image: install the packages of image/packages.list it lacks')
    s.add_argument('--add', action='append', metavar='PKG[,PKG...]',
                   help='with --from: extra packages to add (prefer editing image/packages.list)')
    s.add_argument('--output', '-o', metavar='PATH', help='output file or directory (default: .)')
    s.add_argument('--dry-run', action='store_true', help='write and print the definition, do not build')
    s.set_defaults(func=_cmd_image_build)

    s = isub.add_parser('install', help='install the first image of a label')
    s.add_argument('image')
    s.set_defaults(func=_cmd_image_install)

    s = isub.add_parser('upgrade', help='install rN+1 of a label, after checking that it only adds packages')
    s.add_argument('image')
    s.set_defaults(func=_cmd_image_upgrade)

    s = isub.add_parser('list', help='list installed labels and revisions')
    s.set_defaults(func=_cmd_image_list)

    s = isub.add_parser('rollback', help='make another installed revision current')
    s.add_argument('label')
    s.add_argument('revision', metavar='rN')
    s.set_defaults(func=_cmd_image_rollback)

    nat = sub.add_parser('native', help='labels without a container: build and run on the host system')
    nsub = nat.add_subparsers(dest='native_command', metavar='action')
    s = nsub.add_parser('init', help='create a native label for this host (no image needed)')
    s.add_argument('--label', help='its name (default: <ID>-<VERSION_ID>-native, from /etc/os-release)')
    s.add_argument('--modules', default='auto', metavar='auto|own|INIT',
                   help='module command for its modulefiles: auto (default: the host\'s if it is Lmod or Environment '
                        'Modules >= 4, else own), own (Environment Modules built by etabli into the label), or the '
                        'bash init script of a module command')
    s.add_argument('--force', action='store_true', help='rewrite native.json of an existing native label')
    s.set_defaults(func=_cmd_native_init)

    s = sub.add_parser('catalogue', help='list the components etabli knows how to install')
    s.set_defaults(func=_cmd_catalogue)

    cmp_ = sub.add_parser('compiler', help='install compilers')
    csub = cmp_.add_subparsers(dest='compiler_command', metavar='action')
    s = csub.add_parser('add', help='install a compiler, its libraries (unless --no-libs) and their modulefiles, '
                       'then the modulefiles of its variants (nvhpc/26.11-cuda13.4), which share its libraries; '
                       'a variant alone (version 26.11-cuda13.4) needs its compiler installed')
    s.add_argument('name')
    s.add_argument('version')
    s.add_argument('--no-libs', action='store_true', help='the compiler only')
    _build_options(s)
    s.set_defaults(func=_cmd_compiler_add)

    lib = sub.add_parser('libs', help='install libraries')
    lsub = lib.add_subparsers(dest='libs_command', metavar='action')
    s = lsub.add_parser('install', help='install the libraries of a compiler (e.g. nvhpc/26.9), or a core library (e.g. mkl/2026.0)')
    s.add_argument('spec', nargs='+', metavar='NAME/VERSION')
    s.add_argument('--only', action='append', metavar='LIB[,LIB...]',
                   help='with a compiler: only these libraries (and those they require)')
    _build_options(s)
    s.set_defaults(func=_cmd_libs_install)

    s = sub.add_parser('status', help='installed, partial and failed components')
    s.add_argument('--label')
    s.set_defaults(func=_cmd_status)

    s = sub.add_parser('debug', help='open a shell on a failed build, in its environment')
    s.add_argument('component', help='e.g. nvhpc-26.9/hdf5/1.14.6 or libs/core/ucx/1.17.0 (see etabli status)')
    s.add_argument('--label')
    s.add_argument('--xterm', action='store_true', help='in a new xterm')
    s.set_defaults(func=_cmd_debug)

    mod = sub.add_parser('modules', help='modulefiles inside the image')
    msub = mod.add_subparsers(dest='modules_command', metavar='action')
    s = msub.add_parser('refresh', help='rewrite the modulefiles of the installed components (after a code upgrade)')
    s.add_argument('--label')
    s.set_defaults(func=_cmd_modules_refresh)

    s = sub.add_parser('host-module', help='write the host modulefile that puts this etabli in PATH')
    s.add_argument('--output', '-o', metavar='PATH',
                   help='default: <root>/modulefiles-host/etabli/<version>')
    s.add_argument('--print', dest='print_', action='store_true', help='print it instead')
    s.set_defaults(func=_cmd_host_module)

    s = sub.add_parser('shell', help='interactive shell in the image')
    _run_options(s)
    s.set_defaults(func=_cmd_shell)

    s = sub.add_parser('exec', help='run a command in the image')
    _run_options(s)
    s.add_argument('command', nargs=argparse.REMAINDER, help='command and arguments')
    s.set_defaults(func=_cmd_exec)

    return p


def main(argv=None):
    p = parser()
    a = p.parse_args(argv)
    if not getattr(a, 'func', None):
        if a.command in ('image', 'compiler', 'libs', 'modules', 'native'):
            p.parse_args([a.command, '--help'])
        p.print_help()
        return 2
    try:
        from .config import Config
        cfg = Config(a.site)
        r = a.func(cfg, a)
        return r or 0
    except Die as e:
        sys.stderr.write('etabli: error: %s\n' % e)
        return 1
    except KeyboardInterrupt:
        sys.stderr.write('etabli: interrupted\n')
        return 130
