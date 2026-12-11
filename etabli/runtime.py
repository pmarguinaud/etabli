"""Container runtime backends. Everything that names a runtime command lives here."""

import json
import os

from .util import die, run, warn


class Singularity(object):
    """exec_argv takes the same request in every runtime: the command, binds, the starting directory, GPUs, a clean
    environment, and the home, a pair (host directory, home in the container) or None (the runtime's default)."""

    command = 'singularity'
    env_prefix = 'SINGULARITYENV_'
    tmp_variable = 'SINGULARITY_TMPDIR'
    image_suffix = '.sif'
    # a container: binds and the home are the runtime's (Native: the host's)
    isolates = True

    def __init__(self, cfg):
        self.cfg = cfg
        self.unset_env = cfg.getlist('run', 'unset_env')

    def host_env(self, extra=None, container=None, clean=False):
        """Environment for the runtime process.

        extra: variables for the runtime process itself;
        container: variables to set inside the container;
        clean: only those reach the container (done here by exec_argv's cleanenv).
        """
        env = dict(os.environ)
        for v in self.unset_env:
            env.pop(v, None)
        env.update(extra or {})
        for k, v in (container or {}).items():
            env[self.env_prefix + k] = v
        return env

    # --- images -----------------------------------------------------------

    def build(self, definition, output, tmpdir, proxy=None):
        env = {self.tmp_variable: tmpdir, 'TMPDIR': tmpdir}
        if proxy:
            for v in ('http_proxy', 'https_proxy', 'HTTP_PROXY', 'HTTPS_PROXY'):
                env[v] = proxy
        # --force also lets %labels override labels inherited from a localimage parent
        argv = [self.command, 'build', '--force', '--fakeroot', output, definition]
        run(argv, env=self.host_env(env), cwd=os.path.dirname(definition))

    def labels(self, image):
        p = run([self.command, 'inspect', '--json', '--labels', image],
                env=self.host_env(), capture=True)
        try:
            data = json.loads(p.stdout)
            return data['data']['attributes']['labels'] or {}
        except (ValueError, KeyError, TypeError):
            pass
        labels = {}
        for line in p.stdout.splitlines():
            if ':' in line:
                k, v = line.split(':', 1)
                labels[k.strip()] = v.strip()
        return labels

    def read_file(self, image, path):
        p = run([self.command, 'exec', '--contain', '--no-home', image, 'cat', path],
                env=self.host_env(), capture=True)
        return p.stdout

    # --- running ----------------------------------------------------------

    def exec_argv(self, image, argv, binds=(), pwd=None, gpu=False, shell=False, cleanenv=False, home=None):
        cmd = [self.command, 'shell' if shell else 'exec']
        if cleanenv:
            # only the variables given with env_prefix reach the container
            cmd.append('--cleanenv')
        if gpu:
            cmd.append('--nv')
        if home:
            # not the current directory, which the runtime mounts by itself (etabli mounts it when it is not in the
            # hidden part of the home)
            cmd += ['--home', '%s:%s' % home, '--no-mount', 'cwd']
        for b in binds:
            cmd += ['--bind', b]
        if pwd:
            cmd += ['--pwd', pwd]
        cmd.append(image)
        return cmd + list(argv)

    def home_paths(self, home):
        """The paths of the home in the container, all to cover with the label's home."""
        return [home]


class Apptainer(Singularity):

    command = 'apptainer'
    env_prefix = 'APPTAINERENV_'
    tmp_variable = 'APPTAINER_TMPDIR'


class Native(object):
    """No container: the commands run on the host, for the labels made by `etabli native init`."""

    command = None
    env_prefix = ''
    isolates = False
    # the variables of the host kept in a clean environment (builds): enough to find the system's tools
    CLEAN_PATH = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'

    def __init__(self, cfg):
        self.cfg = cfg

    def host_env(self, extra=None, container=None, clean=False):
        if clean:
            env = {'PATH': self.CLEAN_PATH}
            for v in ('HOME', 'USER', 'LOGNAME', 'TERM', 'DISPLAY', 'XAUTHORITY'):
                if v in os.environ:
                    env[v] = os.environ[v]
        else:
            env = dict(os.environ)
        env.update(extra or {})
        env.update(container or {})
        return env

    def exec_argv(self, image, argv, binds=(), pwd=None, gpu=False, shell=False, cleanenv=False, home=None):
        # binds, GPUs and home: the host's own; cleanenv: see host_env
        if pwd:
            return ['/bin/sh', '-c', 'cd "$0" && exec "$@"', pwd] + list(argv)
        return list(argv)

    def home_paths(self, home):
        return [home]


class HostRoot(Singularity):
    """A native label's runtime with home = label: the host's system in Apptainer or SingularityCE, on a skeleton of
    the host's root (native.host_root) with the host's directories bound on it. Only the home differs from the host."""

    def __init__(self, cfg, lab, command):
        Singularity.__init__(self, cfg)
        self.lab = lab
        self.command = command
        if 'singularity' in os.path.basename(command):
            self.env_prefix, self.tmp_variable = Singularity.env_prefix, Singularity.tmp_variable
        else:
            self.env_prefix, self.tmp_variable = Apptainer.env_prefix, Apptainer.tmp_variable

    def exec_argv(self, image, argv, binds=(), pwd=None, gpu=False, shell=False, cleanenv=False, home=None):
        # image: none, the skeleton is the image; home: required (the skeleton's /home is empty); GPUs: the host's
        # /dev and libraries
        from .native import host_root
        backing, path = home
        caches = [os.path.join(self.lab.dir, 'host-root'),
                  os.path.join(os.path.realpath(os.path.expanduser('~')), self.lab.name, '.etabli')]
        sif, system = host_root(self, caches)
        # HOME: set, not mounted (--no-home would take the home of /etc/passwd)
        cmd = [self.command, 'shell' if shell else 'exec', '--home', path, '--no-mount', 'home,cwd']
        if cleanenv:
            cmd.append('--cleanenv')
        # the home: a bind, before those in it (--home is mounted after the binds, over them)
        for b in system + ['%s:%s' % (backing, h) for h in self.home_paths(path)] + list(binds):
            cmd += ['--bind', b]
        if pwd:
            cmd += ['--pwd', pwd]
        return cmd + [sif] + list(argv)

    def home_paths(self, home):
        # the host's /etc is bound: a home reached through a link (at ECMWF, /home -> /ec/home -> /etc/ecmwf/...) is
        # also there by its real path
        real = os.path.realpath(home)
        return [home] + ([real] if real != home else [])


def host_runtime_command(cfg):
    """The runtime of native labels with home = label: the first command of [run] host_runtime (names in PATH or full
    paths; default: apptainer singularity) that exists, as a full path, or None."""
    import shutil
    for cmd in cfg.getlist('run', 'host_runtime') or ['apptainer', 'singularity']:
        path = cmd if os.path.isabs(cmd) else shutil.which(cmd)
        if path and os.access(path, os.X_OK):
            return path
    return None


def home_mode(cfg):
    mode = cfg.get('run', 'home', 'label')
    if mode not in ('label', 'host'):
        die('[run] home: expected label or host, got %r' % mode)
    return mode


_warned = set()


def for_label(cfg, lab):
    """The runtime of a label: the site's for an image label. A native label: HostRoot with home = label and
    Apptainer or SingularityCE, otherwise none (Native: on the host, the whole home visible)."""
    if not lab.native:
        return get(cfg)
    if home_mode(cfg) == 'label':
        cmd = host_runtime_command(cfg)
        if cmd:
            return HostRoot(cfg, lab, cmd)
        if lab.name not in _warned:
            _warned.add(lab.name)
            warn('[run] home = label: none of %s (host_runtime) for the native label %s: on the host, the whole home '
                 'visible' % (' '.join(cfg.getlist('run', 'host_runtime') or ['apptainer', 'singularity']), lab.name))
    return Native(cfg)


RUNTIMES = {'singularity': Singularity, 'apptainer': Apptainer}


def get(cfg):
    name = cfg.get('run', 'runtime', 'singularity')
    cls = RUNTIMES.get(name)
    if cls is None:
        die('[run] runtime: unknown runtime %r (known: %s)' % (name, ', '.join(sorted(RUNTIMES))))
    rt = cls(cfg)
    cmd = cfg.get('run', 'runtime_command', '')
    if cmd:
        rt.command = cmd
    return rt
