"""shell and exec: run in an installed image, or on the host's system for a native label, with the site's binds."""

import os
import sys

from . import image, runtime
from .util import CODE_DIR, die, is_under, open_text, quote, warn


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
    """List of bind specifications, from the site config, --bind, ETABLI_BINDS and TMPDIR. home_label: the host directory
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
    # the job's TMPDIR (mpirun's session directory, compilers); the runtime mounts /tmp and /var/tmp itself. Not one in
    # the hidden home: its mount point there would be removed by the next job's start, under the containers of this one
    tmp = os.environ.get('TMPDIR', '')
    if os.path.isabs(tmp) and os.path.isdir(tmp) and not any(c in tmp for c in ':,'):
        tmp = os.path.normpath(tmp)
        if not any(is_under(tmp, t) for t in ['/tmp', '/var/tmp'] + ([home] if home_label else [])):
            add(tmp, False)
    # with home = label, a current directory in the hidden part of the home is not mounted (label_home: $HOME)
    if not any(is_under(cwd, t) for t in tops) and not (home_label and is_under(cwd, home)):
        add(cwd, False)
    return specs


def home_keep(cfg, lab_home):
    """Entries of the home kept in the container: [run] home_keep, and the user's <label home>/.etabli-keep."""
    names = cfg.getlist('run', 'home_keep')
    f = os.path.join(lab_home, '.etabli-keep')
    if os.path.isfile(f):
        with open_text(f) as fh:
            names += [ln.strip() for ln in fh if ln.strip() and not ln.strip().startswith('#')]
    keep = []
    for n in names:
        n = n.strip('/')
        if (not n) or n.startswith('..') or ('/..' in n):
            die('home_keep: %r: expected a path relative to the home' % n)
        if n not in keep:
            keep.append(n)
    return keep


def label_home_dir(lab):
    """~/<label> (real path), the home of the label's containers: created on first use, with a .bashrc."""
    lab_home = os.path.join(os.path.realpath(os.path.expanduser('~')), lab.name)
    new = not os.path.isdir(lab_home)
    if new:
        os.makedirs(lab_home, 0o700)
    bashrc = os.path.join(lab_home, '.bashrc')
    if not os.path.lexists(bashrc):
        with open_text(os.path.join(CODE_DIR, 'etabli', 'data', 'home_bashrc')) as f:
            text = f.read()
        with open_text(bashrc, 'w') as f:
            f.write(text.replace('@LABEL@', lab.name))
    if new:
        warn('%s created: the home of %s containers (its .bashrc is read by etabli shell and exec)'
             % (lab_home, lab.name))
    # the mount point of ~/<label> in itself, made by etabli before the home became .etabli/home
    old = os.path.join(lab_home, lab.name)
    if os.path.isdir(old) and not os.path.islink(old) and not os.listdir(old):
        os.rmdir(old)
    return lab_home


def _empty(path):
    """An empty directory or file: a mount point (left by an earlier etabli), not the user's."""
    if os.path.islink(path):
        return False
    if os.path.isdir(path):
        return not os.listdir(path)
    return os.path.isfile(path) and (os.path.getsize(path) == 0)


def _mount_point(point, src, made):
    """An empty directory or file at point, for a bind of src; made: the top-level names created."""
    if os.path.lexists(point):
        if (os.path.isdir(point) == os.path.isdir(src)) or (not _empty(point)):
            return
        if os.path.isdir(point):
            os.rmdir(point)
        else:
            os.unlink(point)
    if os.path.isdir(src):
        os.makedirs(point, 0o700)
    else:
        if not os.path.isdir(os.path.dirname(point)):
            os.makedirs(os.path.dirname(point), 0o700)
        open_text(point, 'a').close()
    made.add(point)


def home_specs(cfg, lab, lab_home, specs, homes):
    """The container's home with home = label: (backing directory, bind specs). homes: the paths of the home in the
    container (rt.home_paths).

    The home is <label home>/.etabli/home (the backing directory), with on it: the label home at its own path, its
    dotfiles (~/<label>/.bashrc is ~/.bashrc), the kept entries of the home (a dotfile of the label wins, unless empty),
    then specs. A dotfile directory created in the home by a container is moved into the label home at the next start, to
    be bound from there; a single file stays in the backing directory, where it can be replaced by renaming (vim's
    viminfo, bash's history): bound on its own, it could not. A bind needs a mount point: created empty, in the backing
    directory (or the label home), and recorded, so that it is not taken for the user's when it is no longer used."""
    import fcntl
    real = os.path.realpath(os.path.expanduser('~'))
    meta = os.path.join(lab_home, '.etabli')
    backing = os.path.join(meta, 'home')
    record = os.path.join(meta, 'home-mounts')
    if not os.path.isdir(backing):
        os.makedirs(backing, 0o700)
    with open_text(os.path.join(meta, '.home-lock'), 'w') as lock:
        # the ranks of a job may all start here
        fcntl.flock(lock, fcntl.LOCK_EX)
        made = set()
        if os.path.isfile(record):
            with open_text(record) as f:
                made = set(ln.rstrip('\n') for ln in f if ln.strip())
        keep = home_keep(cfg, lab_home)
        # dotfile directories created in the home by a container: into the label home (single files stay)
        for n in sorted(os.listdir(backing)):
            p = os.path.join(backing, n)
            if (not n.startswith('.')) or (p in made) or (n in keep) or any(is_under(m, p) for m in made):
                continue
            if os.path.islink(p) or not os.path.isdir(p):
                continue
            if os.path.lexists(os.path.join(lab_home, n)):
                warn('%s: also in %s, which is used' % (p, lab_home))
                continue
            os.rename(p, os.path.join(lab_home, n))
        out = ['%s:%s' % (lab_home, os.path.join(h, lab.name)) for h in homes]
        mine = set()
        for n in sorted(os.listdir(lab_home)):
            p = os.path.join(lab_home, n)
            if n.startswith('.') and (n != '.etabli') and os.path.exists(p) and not ((n in keep) and _empty(p)):
                mine.add(n)
                out += ['%s:%s' % (p, os.path.join(h, n)) for h in homes]
        for n in keep:
            src = os.path.join(real, n)
            own = os.path.join(lab_home, n)
            if (n.split('/')[0] in mine) and os.path.exists(own) and not _empty(own):
                continue        # the label's own
            if os.path.exists(src):
                out += ['%s:%s' % (os.path.realpath(src), os.path.join(h, n)) for h in homes]
        out += list(specs)
        # a mount point is made in the host directory of the closest bind above it (the home: the backing directory)
        pairs = []
        for spec in out:
            parts = spec.split(':')
            pairs.append((parts[0], parts[1] if len(parts) > 1 else parts[0]))
        covers = [(backing, h) for h in homes + [real]] + [(s, d) for (s, d) in pairs if os.path.isdir(s)]
        used = set()
        for i, (src, dest) in enumerate(pairs):
            best = None
            for k, (s, d) in enumerate(covers):
                if (dest == d) or not is_under(dest, d):
                    continue
                if (k > len(homes)) and (pairs.index((s, d)) >= i):
                    continue        # mounted after this one
                if (best is None) or (len(d) > len(best[1])):
                    best = (s, d)
            if best is None:
                continue
            point = os.path.join(best[0], os.path.relpath(dest, best[1]))
            used.add(point)
            _mount_point(point, src, made)
        # mount points no longer used: removed if still empty, otherwise the user's now (a file put in their place)
        for p in sorted(made - used, reverse=True):
            if os.path.lexists(p) and _empty(p):
                if os.path.isdir(p):
                    os.rmdir(p)
                else:
                    os.unlink(p)
            made.discard(p)
        with open_text(record + '.tmp', 'w') as f:
            f.write(''.join(p + '\n' for p in sorted(made)))
        os.rename(record + '.tmp', record)
    return backing, out


def label_home(cfg, lab, extra_binds=(), homes=None):
    """shell and exec with home = label: (home, label home, backing directory, bind specs, pwd). The container sees
    ~/<label> at its own path, its dotfiles in the home, the kept entries of the home, and none of the rest (home_specs);
    a current directory in the hidden part: the home, with a warning."""
    home = os.path.abspath(os.path.expanduser('~'))
    real = os.path.realpath(home)
    homes = homes or [home]
    lab_home = label_home_dir(lab)
    backing, specs = home_specs(cfg, lab, lab_home, binds(cfg, extra_binds, home_label=lab_home), homes)
    cwd = os.getcwd()
    pwd = cwd
    shown = [s.split(':')[1] if ':' in s else s for s in specs]
    if any(is_under(cwd, h) for h in homes + [real]) and not any(is_under(cwd, d) for d in shown):
        pwd = home
        if cwd not in (home, real):
            warn('%s is hidden in %s containers (home = label in [run]): starting in %s'
                 % (cwd, lab.name, home))
    return home, lab_home, backing, specs, pwd


def gpu_wanted(cfg):
    g = cfg.get('run', 'gpu', 'auto')
    if g == 'auto':
        return os.path.exists('/dev/nvidia0')
    if g in ('nv', 'yes', 'on'):
        return True
    if g in ('none', 'no', 'off'):
        return False
    die('[run] gpu: expected auto, nv or none, got %r' % g)


def host_modules(cfg):
    m = cfg.get('run', 'host_modules', 'hide')
    if m not in ('hide', 'keep'):
        die('[run] host_modules: expected hide or keep, got %r' % m)
    return m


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
        'ETABLI_HOST_MODULES': host_modules(cfg),
        'ETABLI_MODULES_INIT': lab.modules_init(),
        # every bash in the container gets the module command and the label's modules
        'BASH_ENV': os.path.join(CODE_DIR, 'etabli', 'data', 'bash_env.sh'),
    }
    if not rt.isolates:
        # a native label without a container
        if extra_binds:
            die('--bind: %s runs on the host (no Apptainer), there is nothing to bind' % lab.name)
        cmd = rt.exec_argv(path, argv)
    elif runtime.home_mode(cfg) == 'label':
        home = os.path.abspath(os.path.expanduser('~'))
        home, lab_home, backing, specs, pwd = label_home(cfg, lab, extra_binds, rt.home_paths(home))
        container_env['ETABLI_HOME_LABEL'] = lab_home
        if not is_shell:
            # etabli exec: through bash, which reads the label's ~/.bashrc (bash_env.sh)
            argv = ['bash', '-c', 'exec "$@"', 'etabli'] + list(argv)
        cmd = rt.exec_argv(path, argv, binds=specs, pwd=pwd, gpu=gpu_wanted(cfg), home=(backing, home))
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
