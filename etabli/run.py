"""shell and exec: run in an installed image, with the site's binds, or on the host for a native label."""

import os
import sys

from . import image, runtime
from .util import CODE_DIR, die, is_under, quote, warn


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


def binds(cfg, extra=(), home_label=None):
    """List of bind specifications, from the site config, --bind and ETABLI_BINDS. home_label: the host directory
    that replaces the home (home = label); the home is not mounted then."""
    root = cfg.root()
    home = os.path.realpath(os.path.expanduser('~'))
    cwd = os.getcwd()
    specs = []
    tops = [home_label] if home_label else [home]  # mounted by the runtime itself, or by label_home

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
    # with home = label, a current directory in the hidden part of the home is not mounted (label_home: $HOME)
    if not any(is_under(cwd, t) for t in tops) and not (home_label and is_under(cwd, home)):
        add(cwd, False)
    return specs


def home_keep(cfg, lab_home):
    """Entries of the home kept in the container: [run] home_keep, and the user's <label home>/.etabli-keep."""
    names = cfg.getlist('run', 'home_keep')
    f = os.path.join(lab_home, '.etabli-keep')
    if os.path.isfile(f):
        with open(f) as fh:
            names += [ln.strip() for ln in fh if ln.strip() and not ln.strip().startswith('#')]
    keep = []
    for n in names:
        n = n.strip('/')
        if (not n) or n.startswith('..') or ('/..' in n):
            die('home_keep: %r: expected a path relative to the home' % n)
        if n not in keep:
            keep.append(n)
    return keep


def label_home(cfg, lab, extra_binds=(), native=False):
    """The container's home for a label (home = label): (home, label home, bind specs, pwd).

    The container sees ~/<label> as its home (so ~/.bashrc is ~/<label>/.bashrc), ~/<label> at its own path, the
    kept entries of the home, and none of the rest. A bind to a path in the home needs a mount point in ~/<label>:
    it is created there, empty. native: the container's root is the host's (host_root), where the home is also
    reachable by its real path (a link chain at ECMWF): it is covered too, and the home itself is a bind (in the
    runtime's --home, it would be mounted after, and over, the kept entries)."""
    home = os.path.abspath(os.path.expanduser('~'))
    real = os.path.realpath(home)
    homes = [home] + ([real] if (native and real != home) else [])
    lab_home = os.path.join(real, lab.name)
    new = not os.path.isdir(lab_home)
    if new:
        os.makedirs(lab_home, 0o700)
    bashrc = os.path.join(lab_home, '.bashrc')
    if not os.path.lexists(bashrc):
        with open(os.path.join(CODE_DIR, 'etabli', 'data', 'home_bashrc')) as f:
            text = f.read()
        with open(bashrc, 'w') as f:
            f.write(text.replace('@LABEL@', lab.name))
    if new:
        warn('%s created: the home of %s containers (its .bashrc is read by etabli shell and exec)'
             % (lab_home, lab.name))
    specs = []
    if native:
        specs += ['%s:%s' % (lab_home, h) for h in homes]
    specs += ['%s:%s' % (lab_home, os.path.join(h, lab.name)) for h in homes]
    for n in home_keep(cfg, lab_home):
        src = os.path.join(real, n)
        if os.path.exists(src):
            specs += ['%s:%s' % (os.path.realpath(src), os.path.join(h, n)) for h in homes]
    specs += binds(cfg, extra_binds, home_label=lab_home)
    # mount points in ~/<label> for what is mounted in the home
    for spec in specs:
        parts = spec.split(':')
        src, dest = parts[0], (parts[1] if len(parts) > 1 else parts[0])
        for h in homes:
            if (not is_under(dest, h)) or (dest == h) or is_under(dest, os.path.join(h, lab.name)):
                continue
            point = os.path.join(lab_home, os.path.relpath(dest, h))
            if os.path.lexists(point):
                continue
            if os.path.isdir(src):
                os.makedirs(point, 0o700)
            else:
                if not os.path.isdir(os.path.dirname(point)):
                    os.makedirs(os.path.dirname(point), 0o700)
                open(point, 'a').close()
    cwd = os.getcwd()
    pwd = cwd
    shown = [s.split(':')[1] if ':' in s else s for s in specs if s.split(':')[1:2] not in ([h] for h in homes)]
    if any(is_under(cwd, h) for h in homes + [real]) and not any(is_under(cwd, d) for d in shown):
        pwd = home
        if cwd not in (home, real):
            warn('%s is hidden in %s containers (home = label in [run]): starting in %s, that is %s'
                 % (cwd, lab.name, home, lab_home))
    return home, lab_home, specs, pwd


def gpu_wanted(cfg):
    g = cfg.get('run', 'gpu', 'auto')
    if g == 'auto':
        return os.path.exists('/dev/nvidia0')
    if g in ('nv', 'yes', 'on'):
        return True
    if g in ('none', 'no', 'off'):
        return False
    die('[run] gpu: expected auto, nv or none, got %r' % g)


def _launch(cfg, argv, label, revision, extra_binds, print_only, is_shell=False):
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
    mode = cfg.get('run', 'home', 'label')
    if mode not in ('label', 'host'):
        die('[run] home: expected label or host, got %r' % mode)
    if lab.native and mode == 'label':
        # the host's system in Apptainer, to show the label's home in place of the user's
        host_rt = runtime.host_root_runtime(cfg)
        if host_rt is None:
            warn('[run] home = label: no Apptainer (%s) for the native label %s: the whole home is visible'
                 % (cfg.get('run', 'apptainer', 'apptainer'), lab.name))
            mode = 'host'
        else:
            rt = host_rt
    if mode == 'label':
        home, lab_home, specs, pwd = label_home(cfg, lab, extra_binds, native=lab.native)
        container_env['ETABLI_HOME_LABEL'] = lab_home
        if not is_shell:
            # etabli exec: through bash, which reads the label's ~/.bashrc (bash_env.sh)
            argv = ['bash', '-c', 'exec "$@"', 'etabli'] + list(argv)
        if lab.native:
            from .native import host_root
            image_path, system = host_root(rt, os.path.join(lab_home, '.etabli'))
            cmd = rt.exec_argv(image_path, argv, binds=system + specs, pwd=pwd)
        else:
            cmd = rt.exec_argv(path, argv, binds=specs, pwd=pwd, gpu=gpu_wanted(cfg),
                               home='%s:%s' % (lab_home, home))
    elif lab.native:
        if extra_binds:
            die('--bind: %s is a native label, there is nothing to bind' % lab.name)
        cmd = rt.exec_argv(None, argv)
    else:
        cmd = rt.exec_argv(path, argv, binds=binds(cfg, extra_binds), pwd=os.getcwd(), gpu=gpu_wanted(cfg))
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
    return _launch(cfg, ['bash', '--rcfile', rc, '-i'], label, revision, extra_binds, print_only, is_shell=True)


def exec_(cfg, argv, label=None, revision=None, extra_binds=(), print_only=False):
    if not argv:
        die('exec: no command given')
    return _launch(cfg, argv, label, revision, extra_binds, print_only)
