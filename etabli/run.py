"""shell and exec: run in an installed image, with the site's binds, or on the host for a native label."""

import os
import sys

from . import image, runtime
from .util import CODE_DIR, die, is_under, quote


def select(cfg, label=None, revision=None):
    """Return (Label, revision number, image path); (Label, None, None) for a native label."""
    if not label:
        label = os.environ.get('ETABLI_LABEL') or cfg.get('run', 'label', '')
    if not label:
        names = image.labels_installed(cfg)
        if len(names) == 1:
            label = names[0]
        elif not names:
            die('no label installed in %s: etabli image install, or etabli native init' % cfg.root())
        else:
            die('several labels installed (%s): choose one with --label' % ', '.join(names))
    lab = image.Label(cfg, label)
    if lab.native:
        if revision:
            die('%s is a native label: it has no revisions' % label)
        return lab, None, None
    if revision:
        rev = image.parse_rev(revision)
    else:
        rev = lab.current()
        if rev is None:
            die('label %s is not installed in %s' % (label, cfg.root()))
    path = lab.path(rev)
    if not os.path.isfile(path):
        die('%s %s is not installed' % (label, image.rev_name(rev)))
    return lab, rev, path


def _split_binds(text):
    return [b for b in text.split(',') if b]


def binds(cfg, extra=()):
    """List of bind specifications, from the site config, --bind and ETABLI_BINDS."""
    root = cfg.root()
    home = os.path.realpath(os.path.expanduser('~'))
    cwd = os.getcwd()
    specs = []
    tops = [home]  # mounted by the runtime itself

    def add(spec, required):
        src = spec.split(':', 1)[0]
        if not os.path.isabs(src):
            die('bind source must be an absolute path: %r' % spec)
        if not os.path.exists(src):
            if required:
                die('bind source does not exist: %s' % src)
            return
        if ':' not in spec and any(is_under(src, t) for t in tops):
            return
        specs.append(spec)
        if ':' not in spec:
            tops.append(src)

    add(root + ':' + root + ':ro', True)
    tops.append(root)
    if not any(is_under(CODE_DIR, t) for t in tops):
        add(CODE_DIR + ':' + CODE_DIR + ':ro', True)
        tops.append(CODE_DIR)
    for b in cfg.getlist('run', 'binds'):
        add(b, False)
    for b in list(extra) + _split_binds(os.environ.get('ETABLI_BINDS', '')):
        add(b, True)
    if not any(is_under(cwd, t) for t in tops):
        add(cwd, False)
    return specs


def gpu_wanted(cfg):
    g = cfg.get('run', 'gpu', 'auto')
    if g == 'auto':
        return os.path.exists('/dev/nvidia0')
    if g in ('nv', 'yes', 'on'):
        return True
    if g in ('none', 'no', 'off'):
        return False
    die('[run] gpu: expected auto, nv or none, got %r' % g)


def _launch(cfg, argv, label, revision, extra_binds, print_only):
    lab, rev, path = select(cfg, label, revision)
    rt = runtime.for_label(cfg, lab)
    container_env = {
        'ETABLI_ROOT': cfg.root(),
        'ETABLI_LABEL': lab.name,
        'ETABLI_REVISION': image.rev_name(rev),
        'ETABLI_IMAGE': path or '',
        'ETABLI_NATIVE': '1' if lab.native else '',
        'ETABLI_MODULES_OWN': '1' if lab.native and lab.native_info()['modules']['kind'] == 'etabli' else '',
        'ETABLI_CODE': CODE_DIR,
        'ETABLI_MODULEPATH': os.path.join(lab.dir, 'modulefiles', 'core'),
        'ETABLI_MODULES_INIT': lab.modules_init(),
        # every bash in the container gets the module command and the label's modules
        'BASH_ENV': os.path.join(CODE_DIR, 'etabli', 'data', 'bash_env.sh'),
    }
    if lab.native:
        if extra_binds:
            die('--bind: %s is a native label, there is nothing to bind' % lab.name)
        cmd = rt.exec_argv(None, argv)
    else:
        cmd = rt.exec_argv(path, argv, binds=binds(cfg, extra_binds), pwd=os.getcwd(),
                           gpu=gpu_wanted(cfg))
    if print_only:
        print(' '.join('%s%s=%s' % (rt.env_prefix, k, quote([v]))
                       for k, v in sorted(container_env.items())) + ' \\\n  ' + quote(cmd))
        return 0
    env = rt.host_env(container=container_env)
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        os.execvpe(cmd[0], cmd, env)
    except OSError as e:
        die('cannot run %s: %s' % (cmd[0], e))


def shell(cfg, label=None, revision=None, extra_binds=(), print_only=False):
    rc = os.path.join(CODE_DIR, 'etabli', 'data', 'shell.rc')
    return _launch(cfg, ['bash', '--rcfile', rc, '-i'], label, revision, extra_binds, print_only)


def exec_(cfg, argv, label=None, revision=None, extra_binds=(), print_only=False):
    if not argv:
        die('exec: no command given')
    return _launch(cfg, argv, label, revision, extra_binds, print_only)
