"""Container runtime backends. Everything that names a runtime command lives here."""

import json
import os

from .util import die, run


class Singularity(object):

    command = 'singularity'
    env_prefix = 'SINGULARITYENV_'
    tmp_variable = 'SINGULARITY_TMPDIR'
    image_suffix = '.sif'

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

    def exec_argv(self, image, argv, binds=(), pwd=None, gpu=False, shell=False, cleanenv=False):
        cmd = [self.command, 'shell' if shell else 'exec']
        if cleanenv:
            # only the variables given with env_prefix reach the container
            cmd.append('--cleanenv')
        if gpu:
            cmd.append('--nv')
        for b in binds:
            cmd += ['--bind', b]
        if pwd:
            cmd += ['--pwd', pwd]
        cmd.append(image)
        return cmd + list(argv)


class Apptainer(Singularity):

    command = 'apptainer'
    env_prefix = 'APPTAINERENV_'
    tmp_variable = 'APPTAINER_TMPDIR'


class Native(object):
    """No container: the commands run on the host, for the labels made by `etabli native init`."""

    command = None
    env_prefix = ''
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

    def exec_argv(self, image, argv, binds=(), pwd=None, gpu=False, shell=False, cleanenv=False):
        # binds and GPUs: the host's own; cleanenv: see host_env
        if pwd:
            return ['/bin/sh', '-c', 'cd "$0" && exec "$@"', pwd] + list(argv)
        return list(argv)


RUNTIMES = {'singularity': Singularity, 'apptainer': Apptainer}


def for_label(cfg, lab):
    """The runtime of a label: none for a native label, else the site's."""
    return Native(cfg) if lab.native else get(cfg)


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
