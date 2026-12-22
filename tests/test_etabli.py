"""Unit tests (standard library unittest; run with Python 3.6 and a recent Python):

    python3 -m unittest discover -s tests -v
"""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from etabli import catalogue, config, image, install, modules, native, run, runtime  # noqa: E402
from etabli.util import Die, is_under, read_text  # noqa: E402


class TmpDir(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='etabli-test-')
        self.env = dict(os.environ)
        for v in ('ETABLI_SITE', 'ETABLI_CONFIG', 'ETABLI_BINDS', 'ETABLI_LABEL', 'TMPDIR'):
            os.environ.pop(v, None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        for d, subdirs, files in os.walk(self.tmp):
            os.chmod(d, 0o755)
            for f in files:
                p = os.path.join(d, f)
                if not os.path.islink(p):
                    os.chmod(p, 0o644)
        shutil.rmtree(self.tmp)

    def write_file(self, name, text):
        path = os.path.join(self.tmp, name)
        if not os.path.isdir(os.path.dirname(path)):
            os.makedirs(os.path.dirname(path))
        with open(path, 'w') as f:
            f.write(text)
        return path

    def cfg(self, text, site='laptop'):
        path = os.path.join(self.tmp, 'user.ini')
        with open(path, 'w') as f:
            f.write(text)
        os.environ['ETABLI_CONFIG'] = path
        return config.Config(site)


class TestConfig(TmpDir):

    def test_interpolation(self):
        os.environ['ETABLI_TEST_VAR'] = 'xyz'
        c = self.cfg('[paths]\nroot = /a/${env:ETABLI_TEST_VAR}  # comment\n')
        self.assertEqual(c.root(), '/a/xyz')
        self.assertEqual(c.get('paths', 'sources'), '/a/xyz/sources')

    def test_dollar_in_environment(self):
        os.environ['ETABLI_TEST_VAR'] = 'a$b'
        c = self.cfg('[paths]\nroot = /${env:ETABLI_TEST_VAR}\n')
        self.assertEqual(c.root(), '/a$b')

    def test_root_required(self):
        c = self.cfg('[paths]\nroot =\n')
        self.assertRaises(Die, c.root)

    def test_unknown_site(self):
        self.assertRaises(Die, config.Config, 'no-such-site')

    def test_site_files_parse(self):
        # variables some site files use, set by the site's login profile
        site_env = {'HPCPERM': '/hpcperm/u', 'SCRATCH': '/scratch/u'}
        saved = dict((k, os.environ.get(k)) for k in site_env)
        os.environ.update(site_env)
        try:
            for site in config.site_files():
                c = config.Config(site)
                c.dump()
        finally:
            for k, v in saved.items():
                if v is None:
                    del os.environ[k]
                else:
                    os.environ[k] = v

    def test_missing_env_variable(self):
        os.environ.pop('ETABLI_TEST_UNSET', None)
        c = self.cfg('[paths]\nroot = ${env:ETABLI_TEST_UNSET}/etabli-root\n')
        with self.assertRaisesRegex(Die, 'environment variable ETABLI_TEST_UNSET is not set'):
            c.root()


class TestManifest(unittest.TestCase):

    old = 'a\t1.0\tamd64\nb\t2.0\tamd64\n'

    def test_add_only(self):
        new = self.old + 'c\t3.0\tamd64\n'
        added, problems = image.compare_manifests(image.parse_manifest(self.old),
                                                  image.parse_manifest(new))
        self.assertEqual(problems, [])
        self.assertEqual(added, ['c:amd64 3.0'])

    def test_removed_and_changed(self):
        new = 'a\t1.1\tamd64\nc\t3.0\tamd64\n'
        added, problems = image.compare_manifests(image.parse_manifest(self.old),
                                                  image.parse_manifest(new))
        self.assertEqual(problems, ['a:amd64 1.0 changed to 1.1', 'b:amd64 2.0 removed'])

    def test_label(self):
        self.assertEqual(image.make_label('ubuntu', '26.04', '20260610T000000Z'),
                         'ubuntu-26.04-20260610')
        self.assertRaises(Die, image.make_label, 'ubuntu', '26.04', 'x')

    def test_packages_list(self):
        pkgs = image.read_packages_list(os.path.join(image.IMAGE_DIR, 'packages.list'))
        self.assertIn('gfortran', pkgs)
        self.assertEqual(len(pkgs), len(set(pkgs)), 'duplicates in image/packages.list')


class FakeRuntime(runtime.Singularity):
    """Images are JSON files: {"labels": {...}, "files": {path: text}}."""

    def labels(self, img):
        with open(img) as f:
            return json.load(f)['labels']

    def read_file(self, img, path):
        with open(img) as f:
            files = json.load(f)['files']
        if path not in files:
            raise Die('no %s in %s' % (path, img))
        return files[path]


class TestInstall(TmpDir):

    def setUp(self):
        TmpDir.setUp(self)
        self.root = os.path.join(self.tmp, 'root')
        self.c = self.cfg('[paths]\nroot = %s\n' % self.root)
        self.orig = runtime.get
        runtime.get = lambda cfg: FakeRuntime(cfg)

    def tearDown(self):
        runtime.get = self.orig
        TmpDir.tearDown(self)

    def make(self, name, revision, manifest, parent=None, label='ubuntu-26.04-20260610'):
        labels = {image.L_LABEL: label, image.L_REVISION: str(revision)}
        if parent:
            labels[image.L_PARENT] = image.sha256(parent)
        path = os.path.join(self.tmp, name)
        with open(path, 'w') as f:
            json.dump({'labels': labels, 'files': {image.MANIFEST: manifest,
                                                   '/etabli/defs/r%d.def' % revision: 'def'}}, f)
        return path

    def test_install_upgrade_rollback(self):
        r1 = self.make('r1.sif', 1, 'a\t1\tamd64\n')
        image.install(self.c, r1)
        lab = image.Label(self.c, 'ubuntu-26.04-20260610')
        self.assertEqual(lab.current(), 1)
        image.install(self.c, r1)                       # idempotent
        self.assertRaises(Die, image.upgrade, self.c, r1)  # not r2

        bad = self.make('bad.sif', 2, 'a\t2\tamd64\n', parent=r1)
        self.assertRaises(Die, image.upgrade, self.c, bad)  # changes a package
        orphan = self.make('orphan.sif', 2, 'a\t1\tamd64\nb\t1\tamd64\n', parent=bad)
        self.assertRaises(Die, image.upgrade, self.c, orphan)  # wrong parent

        r2 = self.make('r2.sif', 2, 'a\t1\tamd64\nb\t1\tamd64\n', parent=r1)
        image.upgrade(self.c, r2)
        self.assertEqual(lab.current(), 2)
        self.assertEqual(lab.revisions(), [1, 2])
        self.assertTrue(os.path.isfile(lab.path(2, '.packages.txt')))
        image.install(self.c, r2)                       # current revision again: no-op

        image.rollback(self.c, lab.name, 'r1')
        self.assertEqual(lab.current(), 1)
        self.assertRaises(Die, image.install, self.c, r2)   # label exists: use upgrade
        image.rollback(self.c, lab.name, 'r2')
        self.assertEqual(run.select(self.c)[1], 2)
        self.assertEqual(run.select(self.c, revision='r1')[1], 1)


class TestImageEnvironment(TestInstall):
    """%environment of built images: locale and CA variables; a revision may add only the CA variables."""

    def definition(self, parent=None):
        self.c = self.cfg('[paths]\nroot = %s\ntmp = %s\n[build]\ncertificates =\n'
                          % (self.root, os.path.join(self.tmp, 'work')))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            image.build(self.c, parent=parent, output=self.tmp, dry_run=True)
        return out.getvalue()

    def parent(self, env):
        pkgs = image.read_packages_list(os.path.join(image.IMAGE_DIR, 'packages.list'))
        manifest = ''.join('%s\t1\tamd64\n' % p for p in pkgs)
        path = self.make('p.sif', 2, manifest)
        with open(path) as f:
            data = json.load(f)
        data['files'][image.ENV_FILE] = '#!/bin/sh\n# Custom environment shell code should follow\n\n' + env
        with open(path, 'w') as f:
            json.dump(data, f)
        return path

    def test_r1(self):
        d = self.definition()
        self.assertIn('export LANG=', d)
        for v in image.CA_FILE_VARS:
            self.assertIn('export %s=/etc/ssl/certs/ca-certificates.crt' % v, d)
        self.assertIn('export SSL_CERT_DIR=/etc/ssl/certs', d)

    def test_revision_adds_ca(self):
        d = self.definition(self.parent('  export LANG=fr_FR.UTF-8\n  export LC_ALL=fr_FR.UTF-8\n'))
        env = d.split('%environment\n', 1)[1].split('\n\n', 1)[0]
        self.assertTrue(env.startswith('  export LANG=fr_FR.UTF-8\n  export LC_ALL=fr_FR.UTF-8\n'))
        self.assertIn('export CURL_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt', env)
        self.assertIn("ADD_PACKAGES=''", read_text(os.path.join(self.tmp, 'work', 'image-build-ubuntu-26.04-20260610-r3',
                                                              'payload', 'params.sh')))

    def test_nothing_to_add(self):
        env = ''.join('export %s\n' % ln.split(' ', 1)[1] for ln in image._ca_lines('/x/ca.crt'))
        self.assertRaises(Die, self.definition, self.parent(env))

    def test_certificates(self):
        crt = self.write_file('site.crt', 'x')
        missing = os.path.join(self.tmp, 'missing.crt')
        c = self.cfg('[build]\ncertificates = %s ?%s\n' % (crt, missing))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(image.build_certificates(c), [crt])
        self.assertIn(missing, err.getvalue())
        c = self.cfg('[build]\ncertificates = %s\n' % missing)
        self.assertRaises(Die, image.build_certificates, c)
        self.assertEqual(image.build_certificates(self.cfg('[build]\ncertificates =\n')), [])


class TestRuntime(TmpDir):
    """The runtime of image labels: auto, and Apptainer installed as `singularity`."""

    def fake(self, name, version):
        path = self.write_file('bin/%s' % name, '#!/bin/sh\necho "%s"\n' % version)
        os.chmod(path, 0o755)
        return path

    def test_flavour(self):
        self.assertEqual(runtime.flavour(self.fake('singularity', 'apptainer version 1.4.5')), 'apptainer')
        self.assertEqual(runtime.flavour(self.fake('a/apptainer', 'singularity-ce version 4.1.1')), 'singularity')
        self.assertEqual(runtime.flavour(self.fake('b/singularity', '')), 'singularity')    # no answer: the name
        self.assertEqual(runtime.flavour(self.fake('c/apptainer', '')), 'apptainer')

    def test_get(self):
        os.environ['PATH'] = os.path.join(self.tmp, 'bin')
        sing = self.fake('singularity', 'apptainer version 1.4.5')
        rt = runtime.get(self.cfg('[run]\nruntime = auto\n'))
        self.assertIsInstance(rt, runtime.Apptainer)                 # Apptainer's alias: Apptainer's variables
        self.assertEqual(rt.command, sing)
        self.assertEqual(rt.env_prefix, 'APPTAINERENV_')
        appt = self.fake('apptainer', 'apptainer version 1.4.5')
        self.assertEqual(runtime.get(self.cfg('[run]\nruntime = auto\n')).command, appt)    # apptainer first
        rt = runtime.get(self.cfg('[run]\nruntime = singularity\n'))
        self.assertEqual((rt.command, rt.env_prefix), ('singularity', 'APPTAINERENV_'))
        ce = self.fake('ce/singularity', 'singularity-ce version 4.1.1')
        rt = runtime.get(self.cfg('[run]\nruntime = auto\nruntime_command = %s\n' % ce))
        self.assertEqual((rt.command, rt.env_prefix, rt.tmp_variable), (ce, 'SINGULARITYENV_', 'SINGULARITY_TMPDIR'))
        os.environ['PATH'] = os.path.join(self.tmp, 'none')
        rt = runtime.get(self.cfg('[run]\nruntime = auto\nhost_runtime = /nonexistent %s\n' % ce))
        self.assertEqual((rt.command, rt.env_prefix), (ce, 'SINGULARITYENV_'))      # host_runtime, outside PATH
        rt = runtime.get(self.cfg('[run]\nruntime = auto\nhost_runtime = /nonexistent\n'))
        self.assertEqual(rt.command, 'singularity')                                   # nothing: fails when run
        self.assertRaises(Die, runtime.get, self.cfg('[run]\nruntime = docker\n'))


class TestStampAccess(TmpDir):

    def test_access_time_now_modification_kept(self):
        top = os.path.join(self.tmp, 'prefix')
        os.makedirs(os.path.join(top, 'include'))
        f = os.path.join(top, 'include', 'mkl.h')
        with open(f, 'w') as fh:
            fh.write('x')
        link = os.path.join(top, 'lib.so')
        os.symlink('include/mkl.h', link)
        old = 1775000000                                  # April 2026, like the files of Intel's installer
        for p in (f, os.path.join(top, 'include'), top):
            os.utime(p, (old, old))
        os.chmod(f, 0o444)                                # read-only files too
        before = time.time() - 5
        install.stamp_access(top)
        for p in (f, os.path.join(top, 'include'), top):
            st = os.stat(p)
            self.assertGreater(st.st_atime, before, p)
            self.assertEqual(int(st.st_mtime), old, p)
        self.assertGreater(os.lstat(link).st_atime, before)


class TestCudaGlibcMath(TmpDir):
    """recipes/cuda-glibc-math.pl on headers with the lines it edits (as in CUDA 12.9)."""

    SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'recipes',
                          'cuda-glibc-math.pl')

    FUNCS = (('double', 'rsqrt'), ('float', 'rsqrtf'), ('double', 'sinpi'), ('float', 'sinpif'),
             ('double', 'cospi'), ('float', 'cospif'))

    def header(self, spec=''):
        h = '#if !defined(__MATH_FUNCTIONS_H__)\n#define __MATH_FUNCTIONS_H__\n'
        for t, f in self.FUNCS:
            h += 'extern __DEVICE_FUNCTIONS_DECL__ __device_builtin__ %-6s                 %s(%s x)%s;\n' % (t, f, t, spec)
        for t, f in self.FUNCS:
            h += '__func__(%s %s(%s a));\n\n' % (t, f, t)
        return h + '#endif\n'

    def source(self):
        s = ''
        for t, f in self.FUNCS:
            const = 'const ' if (f.startswith('rsqrt') or t == 'float') else ''
            s += '__func__(%s %s(%s%s a))\n{\n  return a;\n}\n\n' % (t, f, const, t)
        return s

    def make(self, header, source):
        inc = os.path.join(self.tmp, 'include')
        os.makedirs(os.path.join(inc, 'crt'))
        for name, text in (('math_functions.h', header), ('math_functions.hpp', source)):
            with open(os.path.join(inc, 'crt', name), 'w') as f:
                f.write(text)
            os.chmod(os.path.join(inc, 'crt', name), 0o444)
        os.chmod(os.path.join(inc, 'crt'), 0o555)
        return inc

    def run_script(self, inc):
        import subprocess
        p = subprocess.run(['perl', self.SCRIPT, inc], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True)
        return p.returncode, p.stdout + p.stderr

    def text(self, inc, name):
        return read_text(os.path.join(inc, 'crt', name))

    def test_patch_once(self):
        inc = self.make(self.header(), self.source())
        rc, out = self.run_script(inc)
        self.assertEqual(rc, 0, out)
        self.assertIn('patched', out)
        h, hpp = self.text(inc, 'math_functions.h'), self.text(inc, 'math_functions.hpp')
        self.assertIn('rsqrt(double x) __NV_GLIBC_RSQRT_SPECIFIER;', h)
        self.assertIn('cospif(float x) __NV_GLIBC_PI_SPECIFIER;', h)
        self.assertIn('#if __GLIBC_PREREQ(2,41)', h)
        self.assertIn('#if ! __NV_GLIBC_PI_FUNCS\n__func__(double sinpi(double a));\n#endif', h)
        self.assertIn('__func__(float rsqrtf(const float a) __NV_GLIBC_RSQRT_SPECIFIER)', hpp)
        self.assertIn('#if ! __NV_GLIBC_PI_FUNCS\n__func__(float cospif(const float a))\n{\n  return a;\n}\n#endif\n', hpp)
        # originals kept, modes kept (installed trees are read-only)
        self.assertEqual(self.text(inc, 'math_functions.h.etabli-orig'), self.header())
        self.assertEqual(self.text(inc, 'math_functions.hpp.etabli-orig'), self.source())
        self.assertEqual(os.stat(os.path.join(inc, 'crt')).st_mode & 0o777, 0o555)
        self.assertEqual(os.stat(os.path.join(inc, 'crt', 'math_functions.h')).st_mode & 0o777, 0o444)
        # a second run changes nothing
        rc, out = self.run_script(inc)
        self.assertEqual(rc, 0, out)
        self.assertIn('already patched', out)
        self.assertEqual(self.text(inc, 'math_functions.h'), h)

    def test_cuda13_left_alone(self):
        inc = self.make(self.header(spec=' noexcept(true)'), self.source())
        rc, out = self.run_script(inc)
        self.assertEqual(rc, 0, out)
        self.assertIn('nothing to do', out)
        self.assertEqual(self.text(inc, 'math_functions.h'), self.header(spec=' noexcept(true)'))
        self.assertFalse(os.path.exists(os.path.join(inc, 'crt', 'math_functions.h.etabli-orig')))

    def test_unexpected_headers_refused(self):
        # a host declaration missing: nothing is written
        inc = self.make(self.header().replace('__func__(float sinpif(float a));\n', ''), self.source())
        rc, out = self.run_script(inc)
        self.assertEqual(rc, 1, out)
        self.assertIn('unexpected headers', out)
        self.assertNotIn('__NV_GLIBC', self.text(inc, 'math_functions.h'))
        self.assertFalse(os.path.exists(os.path.join(inc, 'crt', 'math_functions.h.etabli-orig')))


class TestBinds(TmpDir):

    def test_binds(self):
        root = os.path.join(self.tmp, 'root')
        extra = os.path.join(self.tmp, 'extra')
        os.makedirs(root)
        os.makedirs(extra)
        c = self.cfg('[paths]\nroot = %s\n[run]\nbinds = /nonexistent-dir %s\n' % (root, extra))
        os.environ['ETABLI_BINDS'] = '%s:/mnt:ro' % extra
        cwd = os.getcwd()
        try:
            os.chdir(extra)
            b = run.binds(c)
        finally:
            os.chdir(cwd)
        self.assertEqual(b[0], '%s:%s:ro' % (root, root))
        self.assertIn(extra, b)
        self.assertIn('%s:/mnt:ro' % extra, b)
        self.assertNotIn('/nonexistent-dir', b)
        self.assertEqual(b.count(extra), 1)  # cwd below an existing bind is not repeated
        self.assertRaises(Die, run.binds, c, ['/nonexistent-dir'])

    def test_binds_tmpdir(self):
        root, home, job = [os.path.join(self.tmp, d) for d in ('root', 'home', 'job')]
        for d in (root, home + '/tmp', home + '/lab', job + '/sub'):
            os.makedirs(d)
        os.environ['HOME'] = home
        c = self.cfg('[paths]\nroot = %s\n' % root)
        lab_home = home + '/lab'
        real = run.is_under

        def binds(tmpdir, extra=()):
            os.environ['TMPDIR'] = tmpdir
            # self.tmp is itself in /tmp, which the runtime mounts: not taken into account here
            run.is_under = lambda p, d: (d not in ('/tmp', '/var/tmp')) and real(p, d)
            try:
                return run.binds(c, extra, home_label=lab_home)
            finally:
                run.is_under = real
        self.assertIn(job, binds(job))
        self.assertIn(job, binds(job + '/'))
        self.assertNotIn(job + '/sub', binds(job + '/sub', [job]))     # already visible
        for d in (home + '/tmp', job + '/missing', 'relative', ''):
            self.assertNotIn(d, binds(d))
        os.environ['TMPDIR'] = '/tmp'
        self.assertNotIn('/tmp', run.binds(c, home_label=lab_home))

    def test_label_home(self):
        home = os.path.join(self.tmp, 'home')
        root = os.path.join(home, 'root')          # a root in the home: mounted, with a mount point in the home
        for d in ('.ssh', 'proj/sub', 'other'):
            os.makedirs(os.path.join(home, d))
        self.write_file('home/.gitconfig', '[user]\n')
        os.makedirs(os.path.join(root, 'lab', 'images'))
        self.write_file('home/root/lab/images/r1.sif', '')
        os.symlink('r1.sif', os.path.join(root, 'lab', 'images', 'current'))
        os.environ['HOME'] = home
        c = self.cfg('[paths]\nroot = %s\n' % root)
        lab = image.Label(c, 'lab')
        lab_home = os.path.join(home, 'lab')
        backing = os.path.join(lab_home, '.etabli', 'home')
        # mount points left in ~/<label> by an earlier etabli: empty, so the home's .ssh and .gitconfig are used
        os.makedirs(os.path.join(lab_home, '.ssh'))
        self.write_file('home/lab/.gitconfig', '')
        cwd = os.getcwd()
        try:
            os.chdir(os.path.join(home, 'proj', 'sub'))
            h, lh, b, specs, pwd = run.label_home(c, lab)
            self.assertEqual((h, lh, b), (home, lab_home, backing))
            self.assertIn('lab containers', read_text(os.path.join(lab_home, '.bashrc')))
            self.assertIn('%s:%s' % (lab_home, lab_home), specs)                       # ~/<label> in place
            self.assertIn('%s/.bashrc:%s/.bashrc' % (lab_home, home), specs)            # its dotfiles in the home
            self.assertIn('%s/.ssh:%s/.ssh' % (home, home), specs)
            self.assertIn('%s/.gitconfig:%s/.gitconfig' % (home, home), specs)
            self.assertFalse(any('%s/.ssh:' % lab_home in x for x in specs))
            self.assertFalse(any(x.startswith('%s/.etabli' % lab_home) for x in specs))
            self.assertFalse(any('.netrc' in x for x in specs))       # not in the home: skipped
            self.assertFalse(any('/proj' in x for x in specs))        # hidden
            self.assertEqual(pwd, home)                               # the current directory is hidden
            # mount points: in the backing directory, none in ~/<label>
            for n in ('lab', '.ssh', 'root'):
                self.assertTrue(os.path.isdir(os.path.join(backing, n)), n)
            for n in ('.bashrc', '.gitconfig'):
                self.assertTrue(os.path.isfile(os.path.join(backing, n)), n)
            self.assertFalse(os.path.lexists(os.path.join(lab_home, 'lab')))
            self.assertFalse(os.path.lexists(os.path.join(lab_home, 'root')))
            # a dotfile directory made in the home by a container: moved into ~/<label>, then bound from there
            self.write_file('home/lab/.etabli/home/.cache/x', 'x')
            self.write_file('home/lab/.etabli/home/notes', 'x')        # not a dotfile: stays
            self.write_file('home/lab/.etabli/home/.viminfo', 'x')     # a single file: stays, replaceable by renaming
            h, lh, b, specs, pwd = run.label_home(c, lab)
            self.assertFalse(os.path.lexists(os.path.join(lab_home, '.viminfo')))
            self.assertEqual(read_text(os.path.join(backing, '.viminfo')), 'x')
            self.assertFalse(any(sp.endswith(':%s/.viminfo' % home) for sp in specs))
            # moved into ~/<label> by an older release, then moved back over its mount point: the user's, kept
            os.rename(os.path.join(backing, '.viminfo'), os.path.join(lab_home, '.viminfo'))
            h, lh, b, specs, pwd = run.label_home(c, lab)
            self.assertEqual(read_text(os.path.join(backing, '.viminfo')), '')          # its mount point
            os.rename(os.path.join(lab_home, '.viminfo'), os.path.join(backing, '.viminfo'))
            h, lh, b, specs, pwd = run.label_home(c, lab)
            self.write_file('home/lab/.etabli/home/.viminfo', '')                       # emptied
            h, lh, b, specs, pwd = run.label_home(c, lab)
            self.assertTrue(os.path.isfile(os.path.join(backing, '.viminfo')))
            self.assertEqual(read_text(os.path.join(lab_home, '.cache', 'x')), 'x')
            self.assertIn('%s/.cache:%s/.cache' % (lab_home, home), specs)
            self.assertTrue(os.path.isdir(os.path.join(backing, '.cache')))            # now a mount point
            self.assertEqual(os.listdir(os.path.join(backing, '.cache')), [])
            self.assertTrue(os.path.isfile(os.path.join(backing, 'notes')))
            # ~/<label>'s own .gitconfig wins over the home's
            self.write_file('home/lab/.gitconfig', '[user]\nname = lab\n')
            h, lh, b, specs, pwd = run.label_home(c, lab)
            self.assertIn('%s/.gitconfig:%s/.gitconfig' % (lab_home, home), specs)
            self.assertNotIn('%s/.gitconfig:%s/.gitconfig' % (home, home), specs)
            # a mount point no longer used: removed, not moved into ~/<label>
            os.rename(os.path.join(home, '.ssh'), os.path.join(home, 'ssh.old'))
            os.rmdir(os.path.join(lab_home, '.ssh'))
            h, lh, b, specs, pwd = run.label_home(c, lab)
            self.assertFalse(os.path.lexists(os.path.join(backing, '.ssh')))
            self.assertFalse(os.path.lexists(os.path.join(lab_home, '.ssh')))
            # a kept entry in a directory: in the home's .config, then in the label's own .config
            self.write_file('home/.config/git/config', '[user]\n')
            h, lh, b, specs, pwd = run.label_home(c, lab)
            self.assertIn('%s/.config/git:%s/.config/git' % (home, home), specs)
            self.assertTrue(os.path.isdir(os.path.join(backing, '.config', 'git')))     # mount point
            h, lh, b, specs, pwd = run.label_home(c, lab)                               # not moved into ~/<label>
            self.assertFalse(os.path.lexists(os.path.join(lab_home, '.config')))
            os.makedirs(os.path.join(lab_home, '.config', 'tool'))
            h, lh, b, specs, pwd = run.label_home(c, lab)
            i = specs.index('%s/.config:%s/.config' % (lab_home, home))
            self.assertGreater(specs.index('%s/.config/git:%s/.config/git' % (home, home)), i)   # mounted over it
            self.assertTrue(os.path.isdir(os.path.join(lab_home, '.config', 'git')))   # mount point in the label's
            self.write_file('home/lab/.config/git/config', '[user]\nname = lab\n')        # the label's own: wins
            h, lh, b, specs, pwd = run.label_home(c, lab)
            self.assertNotIn('%s/.config/git:%s/.config/git' % (home, home), specs)
            # the user keeps proj: mounted, and the current directory is kept
            self.write_file('home/lab/.etabli-keep', '# mine\nproj\n')
            h, lh, b, specs, pwd = run.label_home(c, lab)
            self.assertIn('%s/proj:%s/proj' % (home, home), specs)
            self.assertEqual(pwd, os.path.join(home, 'proj', 'sub'))
            # in ~/<label>: the same path
            os.chdir(lab_home)
            self.assertEqual(run.label_home(c, lab)[4], lab_home)
            # the command: --home, and etabli exec through bash
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                run.exec_(c, ['true'], print_only=True)
            self.assertIn("--home %s:%s" % (backing, home), out.getvalue())
            self.assertIn("ETABLI_HOME_LABEL=%s" % lab_home, out.getvalue())
            self.assertIn("bash -c 'exec \"$@\"' etabli true", out.getvalue())
        finally:
            os.chdir(cwd)
        with self.assertRaises(Die):
            self.write_file('home/lab/.etabli-keep', '../etc\n')
            run.home_keep(c, lab_home)

    def test_label_home_native(self):
        """A native label: the home is reachable by its real path too (a link at ECMWF)."""
        real = os.path.join(self.tmp, 'real')
        home = os.path.join(self.tmp, 'home')
        os.makedirs(os.path.join(real, '.ssh'))
        os.symlink(real, home)
        root = os.path.join(self.tmp, 'root')
        os.makedirs(os.path.join(root, 'n'))
        self.write_file('root/n/native.json', json.dumps({'modules': {'kind': 'lmod', 'init': '/x'}}))
        os.environ['HOME'] = home
        c = self.cfg('[paths]\nroot = %s\n' % root)
        lab = image.Label(c, 'n')
        lab_home = os.path.join(real, 'n')
        cwd = os.getcwd()
        try:
            os.chdir(real)
            h, lh, b, specs, pwd = run.label_home(c, lab, homes=[home, real])
        finally:
            os.chdir(cwd)
        self.assertEqual((h, lh, pwd), (home, lab_home, home))
        for p in (home, real):
            self.assertIn('%s:%s/n' % (lab_home, p), specs)
            self.assertIn('%s/.ssh:%s/.ssh' % (real, p), specs)
        self.assertTrue(os.path.isdir(os.path.join(lab_home, '.etabli', 'home', '.ssh')))

    def test_host_root(self):
        top = os.path.join(self.tmp, 'top')
        for d in ('usr', 'etc', 'proc', 'opt', 'lost+found'):
            os.makedirs(os.path.join(top, d))
        os.symlink('usr/bin', os.path.join(top, 'bin'))
        os.symlink('/ec/home', os.path.join(top, 'home'))
        self.write_file('top/IMAGE_NAME', 'x')
        self.assertEqual(native.root_layout(top), (['etc', 'opt', 'usr'], {'bin': 'usr/bin'}))
        # a fake Apptainer: `build --force OUT DIR` records DIR's tree in OUT
        fake = self.write_file('apptainer', '#!/bin/sh\n(cd "$4" && find . | sort; readlink bin) > "$3"\n')
        os.chmod(fake, 0o755)

        class Rt(object):
            command = fake
        ro = os.path.join(self.tmp, 'ro')
        os.makedirs(ro, 0o555)
        cache = os.path.join(self.tmp, 'cache')
        sif, system = native.host_root(Rt(), [ro, cache], top)              # the first writable
        self.assertEqual(os.path.dirname(sif), cache)
        self.assertEqual(system, ['/etc', '/opt', '/usr'])
        tree = read_text(sif).split()
        for e in ('./usr', './home', './proc', './var/tmp', './etc/hosts', './etc/passwd', './bin', 'usr/bin'):
            self.assertIn(e, tree)
        self.assertNotIn('./IMAGE_NAME', tree)
        self.assertEqual(sorted(os.listdir(cache)), ['.lock', os.path.basename(sif)])   # no leftovers
        os.chmod(fake, 0o644)
        self.assertEqual(native.host_root(Rt(), [ro, cache], top)[0], sif)    # built once per layout
        os.makedirs(os.path.join(top, 'new'))
        with self.assertRaises(Die):                                          # another layout: built again
            native.host_root(Rt(), [ro, cache], top)
        with self.assertRaises(Die):
            native.host_root(Rt(), [ro], top)                                 # nowhere to build it

    def test_native_launch(self):
        home = os.path.join(self.tmp, 'home')
        os.makedirs(home)
        root = os.path.join(self.tmp, 'root')
        os.makedirs(os.path.join(root, 'n'))
        self.write_file('root/n/native.json', json.dumps({'modules': {'kind': 'lmod', 'init': '/x'}}))
        fake = self.write_file('apptainer', '#!/bin/sh\ntouch "$3"\n')
        os.chmod(fake, 0o755)
        os.environ['HOME'] = home
        c = self.cfg('[paths]\nroot = %s\n[run]\nhost_runtime = %s\n' % (root, fake))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            run.exec_(c, ['true'], print_only=True)
        o = out.getvalue()
        self.assertIn('APPTAINERENV_ETABLI_HOME_LABEL=%s/n' % home, o)
        # the host's directories, then the home
        self.assertRegex(o, r'%s exec --home %s --no-mount home,cwd( --bind /[^/ ]+)* --bind %s/n/.etabli/home:%s ' % (fake, home, home, home))
        self.assertIn(' --bind /usr ', o)
        self.assertRegex(o, r"%s/n/host-root/host-root-[0-9a-f]{12}\.sif bash -c 'exec \"\$@\"' etabli true" % root)
        # SingularityCE: its own variable prefix
        sing = self.write_file('bin/singularity', '#!/bin/sh\ntouch "$3"\n')
        os.chmod(sing, 0o755)
        c = self.cfg('[paths]\nroot = %s\n[run]\nhost_runtime = /nonexistent/apptainer %s\n' % (root, sing))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            run.exec_(c, ['true'], print_only=True)
        self.assertIn('SINGULARITYENV_ETABLI_HOME_LABEL=', out.getvalue())
        self.assertIn('%s exec --home ' % sing, out.getvalue())
        # without Apptainer: on the host, as with home = host
        c = self.cfg('[paths]\nroot = %s\n[run]\nhost_runtime = /nonexistent/apptainer\n' % root)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            run.exec_(c, ['true'], print_only=True)
        self.assertNotIn('apptainer', out.getvalue().split('\\\n')[1])

    def test_bash_env_reads_label_bashrc(self):
        home = os.path.join(self.tmp, 'h')
        self.write_file('h/.bashrc', 'export FROM_BASHRC=yes\n')
        bash_env = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'etabli', 'data',
                                'bash_env.sh')
        import subprocess
        env = {'PATH': '/usr/bin:/bin', 'HOME': home, 'BASH_ENV': bash_env}
        cmd = ['bash', '-c', 'echo "[$FROM_BASHRC]"']
        # stdin not a socket: bash would read ~/.bashrc by itself ("run by a remote shell daemon")
        out = lambda: subprocess.check_output(cmd, env=env, universal_newlines=True, stdin=subprocess.DEVNULL)
        self.assertEqual(out(), '[]\n')
        env['ETABLI_HOME_LABEL'] = home
        self.assertEqual(out(), '[yes]\n')

    def test_is_under(self):
        self.assertTrue(is_under('/a/b', '/a'))
        self.assertTrue(is_under('/a', '/a/'))
        self.assertFalse(is_under('/ab', '/a'))


class TestCatalogue(unittest.TestCase):

    def setUp(self):
        self.cat = catalogue.Catalogue()

    def test_parse(self):
        for e in self.cat.entries.values():
            if e.kind != 'tool':
                self.assertTrue(os.path.isfile(e.recipe), e.recipe)

    def test_libs_order(self):
        rocm = self.cat.compiler('rocm', '24.3.0')
        ids = [c.id for c in self.cat.libs_of(rocm)]
        self.assertEqual(ids, ['libs/core/ucx/1.17.0', 'libs/rocm-24.3.0/openmpi/5.0.7',
                               'libs/rocm-24.3.0/hdf5/1.14.6', 'libs/rocm-24.3.0/netcdf-c/4.9.3',
                               'libs/rocm-24.3.0/netcdf-fortran/4.6.2'])
        only = [c.module for c in self.cat.libs_of(rocm, ['netcdf-fortran'])]
        self.assertEqual(only, ['hdf5/1.14.6', 'netcdf-c/4.9.3', 'netcdf-fortran/4.6.2'])
        nvhpc = self.cat.compiler('nvhpc', '26.9')
        self.assertEqual([c.module_dir for c in self.cat.libs_of(nvhpc)], ['nvhpc-26.9'] * 3)
        with self.assertRaises(Die):
            self.cat.libs_of(nvhpc, ['openmpi'])
        with self.assertRaises(Die):
            self.cat.core_lib('hdf5', '1.14.6')
        self.assertEqual(self.cat.core_lib('mkl', '2026.0').id, 'libs/core/mkl/2026.0')

    def test_recipe_steps(self):
        self.assertEqual(install.recipe_steps(self.cat.entry('nvhpc', '26.9').recipe), ['extract', 'install', 'check'])
        self.assertEqual(install.recipe_steps(self.cat.entry('rocm', '24.3.0').recipe), ['install', 'check'])
        self.assertEqual(install.recipe_steps(self.cat.entry('hdf5', '1.14.6').recipe),
                         ['extract', 'configure', 'build', 'install', 'check'])

    def test_component_from_id(self):
        for cid in ('compilers/intel/2026.1', 'libs/core/ucx/1.17.0', 'libs/nvhpc-26.9/netcdf-c/4.9.3'):
            self.assertEqual(install._component_from_id(self.cat, cid).id, cid)


class TestCatalogueFiles(TmpDir):

    def write(self, name, text):
        path = os.path.join(self.tmp, name)
        with open(path, 'w') as f:
            f.write(text)
        return path

    def test_template(self):
        cat = catalogue.Catalogue()
        e = cat.entry('nvhpc', '27.1')
        self.assertFalse(e.pinned)
        self.assertEqual(e.url, 'https://developer.download.nvidia.com/hpc-sdk/27.1/'
                                'nvhpc_2027_271_Linux_x86_64_cuda_multi.tar.gz')
        self.assertEqual(e.sha256, '')
        self.assertEqual(e.extra()['ETABLI_CUDA'], '12.9')
        self.assertEqual(cat.compiler('nvhpc', '27.1').id, 'compilers/nvhpc/27.1')
        pinned = cat.entry('nvhpc', '26.9')
        self.assertTrue(pinned.pinned)
        self.assertEqual(pinned.file, 'nvhpc_2026_269_Linux_x86_64_cuda_multi.tar.gz')
        self.assertEqual(cat.entry('netcdf-c', '4.9.4').file, 'netcdf-c-4.9.4.tar.gz')
        self.assertIn('/v1_14/v1_14_7/', cat.entry('hdf5', '1.14.7').url)
        self.assertIn('/v5.0/openmpi-5.0.8.', cat.entry('openmpi', '5.0.8').url)
        self.assertIn('nvhpc', cat.templates())
        self.assertIn('rocm', cat.templates())
        self.assertNotIn('intel', cat.templates())
        with self.assertRaises(Die):
            cat.entry('intel', '2027.0')      # no template: one section per version
        r = cat.entry('rocm', '24.4.0')
        self.assertEqual((r.url, r.file), ('', None))   # found at fetch time
        self.assertEqual(r.pattern, 'therock-afar-24.4.0-multiarch-*.tar.bz2')
        self.assertEqual(cat.entry('rocm', '24.3.0').file, 'therock-afar-24.3.0-multiarch-10.1.0-592954c.tar.bz2')
        with self.assertRaises(Die):
            cat.entry('nvhpc', '../26.9')     # not a version
        self.assertEqual(install._component_from_id(cat, 'libs/nvhpc-27.1/hdf5/1.14.6').id,
                         'libs/nvhpc-27.1/hdf5/1.14.6')

    def test_local_catalogue(self):
        root = os.path.join(self.tmp, 'root')
        os.makedirs(root)
        self.write('root/catalogue.ini', '[nvhpc 27.1]\nsha256 = ABC\ncuda = 13.4\n\n'
                                         '[rocm 25.0.0]\nurl = https://x/rocm-25.tar.bz2\n'
                                         'libs = hdf5/1.14.6\n')
        cfg = self.cfg('[paths]\nroot = %s\n' % root)
        cat = catalogue.Catalogue(cfg)
        self.assertEqual(cat.files[1], os.path.join(root, 'catalogue.ini'))
        e = cat.entry('nvhpc', '27.1')
        self.assertTrue(e.pinned)
        self.assertEqual(e.sha256, 'abc')
        self.assertEqual(e.extra()['ETABLI_CUDA'], '13.4')
        self.assertEqual(e.extra()['ETABLI_SDK_MODULE'], 'nvhpc-hpcx-cuda12')   # from [nvhpc]
        self.assertEqual(cat.entry('rocm', '25.0.0').file, 'rocm-25.tar.bz2')
        self.assertEqual(cat.entry('nvhpc', '26.9').sha256[:8], 'd77c7a8f')    # shipped entries kept
        # without a root, only the shipped catalogue
        self.assertEqual(catalogue.Catalogue().files, [catalogue.CATALOGUE])

    def test_etabli_catalogue_adds(self):
        os.environ['ETABLI_CATALOGUE'] = self.write('extra.ini', '[hdf5 1.14.6]\nrecipe = /tmp/my-hdf5.sh\n')
        e = catalogue.Catalogue().entry('hdf5', '1.14.6')
        self.assertEqual(e.recipe, '/tmp/my-hdf5.sh')
        self.assertEqual(e.sha256[:8], 'e4defbac')
        os.environ['ETABLI_CATALOGUE'] = os.path.join(self.tmp, 'missing.ini')
        with self.assertRaises(Die):
            catalogue.Catalogue()

    def test_errors(self):
        os.environ['ETABLI_CATALOGUE'] = self.write('bad.ini', '[nvhpc]\nsha256 = abc\n')
        with self.assertRaises(Die):
            catalogue.Catalogue()
        os.environ['ETABLI_CATALOGUE'] = self.write('bad2.ini', '[foo 1.0]\nkind = lib\nurl = https://x/${vers}.tgz\n')
        with self.assertRaises(Die):
            catalogue.Catalogue()

    def test_sha256_recorded(self):
        src = self.write('payload-1.0.tar.gz', 'first')
        os.environ['ETABLI_CATALOGUE'] = self.write('t.ini', '[foo]\nkind = lib\nurl = file://%s/payload-${version}.tar.gz\n'
                                                             'file = foo-${version}.tar.gz\n' % self.tmp)
        cfg = self.cfg('[paths]\nroot = %s/root\n[build]\nproxy =\n' % self.tmp)
        cat = catalogue.Catalogue(cfg)
        e = cat.entry('foo', '1.0')
        dest = install.fetch(cfg, e)
        self.assertEqual(dest, os.path.join(self.tmp, 'root', 'sources', 'foo-1.0.tar.gz'))
        record = dest + '.sha256'
        got = read_text(record).split()
        self.assertEqual(got, [e.checked_sha256, 'foo-1.0.tar.gz'])
        self.assertEqual(install.fetch(cfg, catalogue.Catalogue(cfg).entry('foo', '1.0')), dest)   # matches
        with open(dest, 'w') as f:
            f.write('changed')
        with self.assertRaises(Die):
            install.fetch(cfg, catalogue.Catalogue(cfg).entry('foo', '1.0'))
        # a pinned sha256 wins over the record
        os.unlink(dest)
        with open(src, 'w') as f:
            f.write('second')
        with self.assertRaises(Die):
            install.fetch(cfg, catalogue.Catalogue(cfg).entry('foo', '1.0'))   # record says 'first'
        os.unlink(record)
        install.fetch(cfg, catalogue.Catalogue(cfg).entry('foo', '1.0'))
        self.assertEqual(read_text(record).split()[0], install.sha256(dest))

    def test_index_pattern(self):
        import http.server
        import threading
        site = os.path.join(self.tmp, 'site', 'flang')
        os.makedirs(site)
        for f in ('therock-afar-24.3.0-multiarch-10.1.0-592954c.tar.bz2', 'therock-afar-24.3.0-multiarch-10.1.0-592954c.txt',
                  'therock-afar-24.4.0-multiarch-10.3.0-a71da8f.tar.bz2', 'therock-afar-24.4.0-multiarch-10.3.0-a71da8f.html',
                  'therock-afar-24.5.0-multiarch-1-aaa.tar.bz2', 'therock-afar-24.5.0-multiarch-2-bbb.tar.bz2'):
            with open(os.path.join(site, f), 'w') as fh:
                fh.write(f)
        top = os.path.join(self.tmp, 'site')

        class Handler(http.server.SimpleHTTPRequestHandler):
            def translate_path(self, path):
                return os.path.join(top, path.lstrip('/'))

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            index = 'http://127.0.0.1:%d/flang/' % server.server_port
            os.environ['ETABLI_CATALOGUE'] = self.write('t.ini', '[rocm]\nindex = %s\n' % index)
            cfg = self.cfg('[paths]\nroot = %s/root\n[build]\nproxy =\n' % self.tmp)
            os.environ.pop('http_proxy', None)
            os.environ.pop('no_proxy', None)
            dest = install.fetch(cfg, catalogue.Catalogue(cfg).entry('rocm', '24.4.0'))
            self.assertEqual(os.path.basename(dest), 'therock-afar-24.4.0-multiarch-10.3.0-a71da8f.tar.bz2')
            self.assertEqual(read_text(dest), os.path.basename(dest))
            with self.assertRaises(Die):          # two builds of 24.5.0
                install.fetch(cfg, catalogue.Catalogue(cfg).entry('rocm', '24.5.0'))
            with self.assertRaises(Die):          # none
                install.fetch(cfg, catalogue.Catalogue(cfg).entry('rocm', '24.6.0'))
            # a file already in sources is used without the listing
            server.shutdown()
            e = catalogue.Catalogue(cfg).entry('rocm', '24.4.0')
            self.assertEqual(install.fetch(cfg, e), dest)
            self.assertEqual(e.url, index + 'therock-afar-24.4.0-multiarch-10.3.0-a71da8f.tar.bz2')
        finally:
            server.shutdown()
            server.server_close()

class TestTrees(TmpDir):

    def tree(self):
        top = os.path.join(self.tmp, 'tree')
        for d in ('a/b', 'c'):
            os.makedirs(os.path.join(top, d))
        for f in ('a/b/f', 'c/g', 'h'):
            self.write_file(os.path.join('tree', f), 'x')
        outside = self.write_file('outside', 'x')
        os.symlink(outside, os.path.join(top, 'a', 'link'))
        return top, outside

    def test_make_read_only(self):
        top, outside = self.tree()
        install.make_read_only(top)
        for d, dirs, files in os.walk(top):
            for n in dirs + files:
                p = os.path.join(d, n)
                if not os.path.islink(p):
                    self.assertEqual(os.stat(p).st_mode & 0o222, 0, p)
        self.assertEqual(os.stat(top).st_mode & 0o222, 0)
        self.assertTrue(os.access(outside, os.W_OK))   # the target of a symbolic link is left alone
        install.remove_tree(top)
        self.assertFalse(os.path.lexists(top))
        self.assertTrue(os.path.isfile(outside))

    def test_remove_tree_unreadable_directory(self):
        top, outside = self.tree()
        os.chmod(os.path.join(top, 'a', 'b'), 0)
        os.chmod(os.path.join(top, 'c'), 0o500)
        install.remove_tree(top)
        self.assertFalse(os.path.lexists(top))
        install.remove_tree(top)                       # nothing to remove: no error
        install.remove_tree(outside)                   # a file
        self.assertFalse(os.path.lexists(outside))


class TestModules(TmpDir):

    def test_modulefiles(self):
        cfg = self.cfg('[paths]\nroot = %s/root\n' % self.tmp)
        cat = catalogue.Catalogue()
        lab = image.Label(cfg, 'ubuntu-26.04-20260610')
        nv = cat.compiler('nvhpc', '26.9')
        modules.write(cat, lab, nv)
        text = read_text(modules.path(lab, nv))
        self.assertIn('conflict intel nvhpc rocm', text)
        self.assertRegex(text, r'setenv +NVHPC_DEFAULT_CUDA 12.9')
        self.assertRegex(text, r'setenv +CUDACXX +\$sdk/cuda/12.9/bin/nvcc\n')
        self.assertNotRegex(text, r'setenv +NVHPC_CUDA_HOME')
        self.assertIn('math_libs/12.9/lib64', text)
        self.assertIn('module use %s/modulefiles/nvhpc-26.9' % lab.dir, text)
        nc = cat.libs_of(nv)[1]
        os.makedirs(os.path.join(lab.dir, nc.id, 'lib', 'pkgconfig'))
        os.makedirs(os.path.join(lab.dir, nc.id, 'bin'))
        modules.write(cat, lab, nc)
        text = read_text(modules.path(lab, nc))
        self.assertIn('prereq nvhpc\nprereq hdf5/1.14.6\n', text)
        self.assertIn('setenv NETCDF_C_ROOT $prefix', text)
        self.assertIn('prepend-path PKG_CONFIG_PATH $prefix/lib/pkgconfig', text)
        self.assertNotIn('lib64', text)
        # UCX takes every UCX_* variable for a setting: no UCX_ROOT/UCX_DIR, but what pkg-config needs
        ucx = cat.core_lib('ucx', '1.17.0')
        os.makedirs(os.path.join(lab.dir, ucx.id, 'lib', 'pkgconfig'))
        modules.write(cat, lab, ucx)
        text = read_text(modules.path(lab, ucx))
        self.assertNotIn('UCX_', text)
        self.assertIn('prepend-path PKG_CONFIG_PATH $prefix/lib/pkgconfig', text)
        self.assertIn('ETABLI_LDFLAGS -Wl,-rpath,$prefix/lib', text)
        self.assertIn('prepend-path PATH', modules.host_text(cfg))

    def fake_nvcc(self, accepted):
        """A fake nvcc that accepts only the host compilers in accepted, and fake g++, g++-13, g++-14 in PATH."""
        bindir = os.path.join(self.tmp, 'fakebin')
        for cxx in ('g++', 'g++-13', 'g++-14'):
            self.write_file('fakebin/%s' % cxx, '#!/bin/sh\nexit 0\n')
            os.chmod(os.path.join(bindir, cxx), 0o755)
        nvcc = self.write_file('sdk/nvcc', '#!/bin/bash\n[ "$1" = -ccbin ] || exit 1\ncase " %s " in *" $2 "*) exit 0;; esac\n'
                               'echo "unsupported GNU version" >&2\nexit 1\n' % ' '.join(accepted))
        os.chmod(nvcc, 0o755)
        os.environ['PATH'] = bindir + ':/usr/bin:/bin'
        return nvcc

    def probe(self, nvcc):
        import subprocess
        d = tempfile.mkdtemp(dir=self.tmp)
        p = subprocess.run(['bash', '-c', modules._CCBIN_PROBE, 'probe', d, nvcc], stdout=subprocess.PIPE,
                           universal_newlines=True)
        return p.stdout.strip() if p.returncode == 0 else None

    def test_nvcc_probe(self):
        """The first host compiler nvcc accepts: g++, then g++-<N> from the newest."""
        self.assertEqual(self.probe(self.fake_nvcc(['g++', 'g++-14'])), 'g++')
        self.assertEqual(self.probe(self.fake_nvcc(['g++-13', 'g++-14'])), 'g++-14')
        self.assertEqual(self.probe(self.fake_nvcc(['g++-13'])), 'g++-13')
        self.assertIsNone(self.probe(self.fake_nvcc([])))

    def test_nvcc_ccbin(self):
        """NVCC_CCBIN in the nvhpc modules: what nvcc of the module's CUDA accepts, or the catalogue's nvcc_ccbin."""
        cfg = self.cfg('[paths]\nroot = %s/root\n' % self.tmp)
        lab = image.Label(cfg, 'ubuntu-26.04-20260610')
        asked = []

        def found(cxx):
            def f(lab, nvcc):
                asked.append(nvcc)
                return cxx
            return f
        saved = modules.nvcc_host_compiler
        try:
            for cxx, expected in (('g++-14', 'setenv NVCC_CCBIN g++-14\n'), ('g++', None), (None, None)):
                modules.nvcc_host_compiler = found(cxx)
                cat = catalogue.Catalogue()
                nv = cat.compiler('nvhpc', '26.11')
                modules.write(cat, lab, nv)
                text = read_text(modules.path(lab, nv))
                if expected:
                    self.assertIn(expected, text)
                else:
                    self.assertNotIn('NVCC_CCBIN', text)
            self.assertTrue(asked[-1].endswith('/compilers/nvhpc/26.11/Linux_x86_64/26.11/cuda/12.9/bin/nvcc'))
            modules.nvcc_host_compiler = found('g++-14')
            for setting, expected in (('none', None), ('g++-13', 'setenv NVCC_CCBIN g++-13\n')):
                os.environ['ETABLI_CATALOGUE'] = self.write_file('c-%s.ini' % setting, '[nvhpc]\nnvcc_ccbin = %s\n' % setting)
                n = len(asked)
                cat = catalogue.Catalogue()
                nv = cat.compiler('nvhpc', '26.11')
                modules.write(cat, lab, nv)
                text = read_text(modules.path(lab, nv))
                self.assertEqual(len(asked), n)                     # nvcc not asked
                if expected:
                    self.assertIn(expected, text)
                else:
                    self.assertNotIn('NVCC_CCBIN', text)
        finally:
            modules.nvcc_host_compiler = saved

    def test_variants(self):
        """Variants and aliases given in the catalogue."""
        cfg = self.cfg('[paths]\nroot = %s/root\n' % self.tmp)
        os.environ['ETABLI_CATALOGUE'] = self.write_file('static.ini', '[nvhpc]\nvariants = cuda13.4 cuda12.9-hpcx2.20\nvariant.cuda13.4 = cuda=13.4 sdk_module=nvhpc-hpcx-cuda13\n'
                        'variant.cuda12.9-hpcx2.20 = sdk_module=nvhpc-hpcx-2.20-cuda12\n'
                        'aliases = cuda12.9 cuda12.9-hpcx2.50 cuda13.4-hpcx2.50=cuda13.4\n')
        cat = catalogue.Catalogue()
        lab = image.Label(cfg, 'ubuntu-26.04-20260610')
        nv = cat.compiler('nvhpc', '26.11')
        self.assertEqual(nv.entry.variants, ['cuda13.4', 'cuda12.9-hpcx2.20'])
        v, h = cat.variants(nv)
        self.assertEqual((h.module, h.libs_tag, h.entry.extra()['ETABLI_CUDA']),
                         ('nvhpc/26.11-cuda12.9-hpcx2.20', 'nvhpc-26.11', '12.9'))
        self.assertEqual(h.entry.extra()['ETABLI_SDK_MODULE'], 'nvhpc-hpcx-2.20-cuda12')
        self.assertEqual(cat.compiler('nvhpc', '26.11-cuda12.9-hpcx2.50').module, 'nvhpc/26.11')    # an alias
        self.assertEqual((v.id, v.module, v.tag, v.install_version),
                         ('compilers/nvhpc/26.11', 'nvhpc/26.11-cuda13.4', 'nvhpc-26.11-cuda13.4', '26.11'))
        self.assertEqual(v.entry.extra()['ETABLI_CUDA'], '13.4')
        self.assertNotIn('ETABLI_VARIANT.CUDA13', nv.entry.extra())
        self.assertEqual(v.entry.variants, [])
        self.assertEqual(v.entry.url, nv.entry.url)
        # the libraries of a variant are the compiler's
        self.assertEqual([c.id for c in cat.libs_of(v)], [c.id for c in cat.libs_of(nv)])
        self.assertEqual(cat.libs_of(v)[0].id, 'libs/nvhpc-26.11/hdf5/1.14.6')
        self.assertEqual(cat.compiler('nvhpc', '27.1-cuda13.4').id, 'compilers/nvhpc/27.1')   # template versions too
        with self.assertRaises(Die):
            cat.compiler('nvhpc', '26.11-cuda11')     # not a variant
        with self.assertRaises(Die):
            cat.compiler('nvhpc', '26.11-cuda12.9-hpcx2.30')
        # its modulefile: the SDK of the compiler, the CUDA of the variant
        modules.write(cat, lab, v)
        text = read_text(modules.path(lab, v))
        self.assertIn('set prefix %s/compilers/nvhpc/26.11\n' % lab.dir, text)
        self.assertIn('source $prefix/modulefiles/nvhpc-hpcx-cuda13/26.11', text)
        self.assertIn('# compilers/nvhpc/26.11, variant nvhpc/26.11-cuda13.4,', text)
        self.assertIn('Linux_x86_64/26.11', text)
        self.assertRegex(text, r'setenv +NVHPC_DEFAULT_CUDA 13.4')
        self.assertRegex(text, r'setenv +CUDACXX +\$sdk/cuda/13.4/bin/nvcc\n')
        self.assertNotRegex(text, r'setenv +NVHPC_CUDA_HOME')
        self.assertIn('module use %s/modulefiles/nvhpc-26.11\n' % lab.dir, text)
        self.assertIn('setenv ETABLI_COMPILER nvhpc/26.11-cuda13.4', text)
        # a variant renamed or dropped: its modulefile removed, not a modulefile etabli did not write
        d = os.path.dirname(modules.path(lab, v))
        self.write_file(os.path.relpath(os.path.join(d, '26.11-cuda13'), self.tmp),
                        '#%Module1.0\n# compilers/nvhpc/26.11, variant nvhpc/26.11-cuda13, written by etabli 0.1\n')
        self.write_file(os.path.relpath(os.path.join(d, '26.11-mine'), self.tmp), '#%Module1.0\n')
        self.assertTrue(modules.remove_old_variants(lab, nv, {'26.11-cuda13.4'}))
        self.assertEqual(sorted(os.listdir(d)), ['26.11-cuda13.4', '26.11-mine'])
        os.unlink(os.path.join(d, '26.11-mine'))
        # usable only if the install has its CUDA
        sdk = os.path.join(lab.dir, nv.id)
        for d in ('modulefiles/nvhpc-hpcx-cuda12', 'modulefiles/nvhpc-hpcx-cuda13', 'Linux_x86_64/26.11/cuda/12.9/bin'):
            os.makedirs(os.path.join(sdk, d))
        self.write_file(os.path.relpath(os.path.join(sdk, 'Linux_x86_64/26.11/cuda/12.9/bin/nvcc'), self.tmp), '')
        for f in ('nvhpc-hpcx-cuda12', 'nvhpc-hpcx-cuda13'):
            self.write_file('root/%s/%s/modulefiles/%s/26.11' % (lab.name, nv.id, f), '#%Module\n')
        self.assertEqual(install.usable_variants(cat, lab, nv), [])
        self.assertTrue(any(p.endswith('cuda/13.4') for p in modules.missing_paths(cat, lab, v)))
        self.write_file(os.path.relpath(os.path.join(sdk, 'Linux_x86_64/26.11/cuda/13.4/bin/nvcc'), self.tmp), '')
        self.assertEqual([x.module for x in install.usable_variants(cat, lab, nv)], ['nvhpc/26.11-cuda13.4'])
        self.write_file('root/%s/%s/modulefiles/nvhpc-hpcx-2.20-cuda12/26.11' % (lab.name, nv.id), '#%Module\n')
        self.assertEqual([x.module for x in install.usable_variants(cat, lab, nv)],
                         ['nvhpc/26.11-cuda13.4', 'nvhpc/26.11-cuda12.9-hpcx2.20'])
        self.assertEqual(modules.missing_paths(cat, lab, nv), [])
        # nvhpc/26.11-cuda12.9: an alias of nvhpc/26.11, in a .modulerc
        self.assertEqual(cat.compiler('nvhpc', '26.11-cuda12.9').module, 'nvhpc/26.11')
        self.assertEqual(cat.libs_of(cat.compiler('nvhpc', '26.11-cuda12.9'))[0].id, 'libs/nvhpc-26.11/hdf5/1.14.6')
        rc = os.path.join(lab.dir, 'modulefiles', 'core', 'nvhpc', '.modulerc')
        self.assertFalse(os.path.exists(rc))            # nvhpc/26.11 not written yet
        modules.write(cat, lab, nv)
        self.assertEqual(read_text(rc).split('\n')[2:6], ['module-alias nvhpc/26.11-cuda12.9 nvhpc/26.11',
                                                           'module-alias nvhpc/26.11-cuda12.9-hpcx2.50 nvhpc/26.11',
                                                           'module-alias nvhpc/26.11-cuda13.4-hpcx2.50 nvhpc/26.11-cuda13.4',
                                                           'module-version nvhpc/26.11 default'])   # not a variant
        self.assertEqual(cat.compiler('nvhpc', '26.11-cuda13.4-hpcx2.50').module, 'nvhpc/26.11-cuda13.4')
        # the alias of a variant whose modulefile is not there: left out
        os.unlink(modules.path(lab, v))
        modules.write(cat, lab, nv)
        self.assertNotIn('cuda13.4', read_text(rc))
        modules.remove(lab, nv, cat)
        self.assertFalse(os.path.exists(rc))
        # a site without variants
        os.environ['ETABLI_CATALOGUE'] = os.path.join(self.tmp, 'novar.ini')
        self.write_file('novar.ini', '[nvhpc]\nvariants =\naliases = cuda12.9 cuda12.9-hpcx2.50 cuda13.4-hpcx2.50=cuda13.4\n')
        self.assertEqual(catalogue.Catalogue().entry('nvhpc', '26.11').aliases, ['cuda12.9', 'cuda12.9-hpcx2.50'])
        with self.assertRaises(Die):
            catalogue.Catalogue().compiler('nvhpc', '26.11-cuda13.4-hpcx2.50')     # no such variant here
        self.assertEqual(catalogue.Catalogue().variants(catalogue.Catalogue().compiler('nvhpc', '26.11')), [])
        self.write_file('novar.ini', '[nvhpc]\nvariants = cuda13.4\nvariant.cuda13.4 = cuda=13.4\naliases = cuda13.4\n')
        with self.assertRaises(Die):
            catalogue.Catalogue()                       # an alias that is a variant
        self.write_file('novar.ini', '[nvhpc]\nvariants = cuda14\n')
        with self.assertRaises(Die):
            catalogue.Catalogue()                       # no variant.cuda14

    def fake_nvhpc(self, lab, version, mods):
        """An installed NVHPC with the SDK modulefiles mods: {name: (cudaver, hpcx dir)}, and its HPC-X directories
        (latest: a link to the newest)."""
        sdk = os.path.join(lab.dir, 'compilers', 'nvhpc', version)
        for name, (cuda, hpcx) in mods.items():
            self.write_file(os.path.relpath(os.path.join(sdk, 'modulefiles', name, version), self.tmp),
                            '#%%Module\nset version %s\nset cudaver %s\nset hpcxmoddir $nvcommdir/hpcx/%s/modulefiles\n'
                            % (version, cuda, hpcx))
            self.write_file(os.path.relpath(os.path.join(sdk, 'Linux_x86_64', version, 'cuda', cuda, 'bin', 'nvcc'),
                                            self.tmp), '')
        hpcx = {}
        for cuda, h in mods.values():
            if h != 'latest':
                hpcx.setdefault(cuda, set()).add(h)
        for cuda, hs in hpcx.items():
            d = os.path.join(sdk, 'Linux_x86_64', version, 'comm_libs', cuda, 'hpcx')
            for h in hs:
                os.makedirs(os.path.join(d, h), exist_ok=True)
            if not os.path.lexists(os.path.join(d, 'latest')):
                os.symlink(sorted(hs)[-1], os.path.join(d, 'latest'))
        self.write_file(os.path.relpath(os.path.join(sdk, install.MARKER), self.tmp), '{}\n')
        return sdk

    def test_variants_found(self):
        """variants = auto: one module per CUDA and HPC-X of the SDK's modulefiles."""
        cfg = self.cfg('[paths]\nroot = %s/root\n' % self.tmp)
        lab = image.Label(cfg, 'ubuntu-26.04-20260610')
        self.fake_nvhpc(lab, '26.11', {
            'nvhpc-hpcx-cuda12': ('12.9', 'latest'), 'nvhpc-hpcx-2.20-cuda12': ('12.9', 'hpcx-2.20'),
            'nvhpc-hpcx-cuda12-openmpi4': ('12.9', 'latest'), 'nvhpc-hpcx-cuda13': ('13.4', 'latest'),
            'nvhpc-hpcx': ('trampoline', 'latest')})
        os.makedirs(os.path.join(lab.dir, 'compilers/nvhpc/26.11/Linux_x86_64/26.11/comm_libs/12.9/hpcx/hpcx-2.50'))
        os.symlink('hpcx-2.50', os.path.join(lab.dir, 'compilers/nvhpc/26.11/Linux_x86_64/26.11/comm_libs/12.9/hpcx/x'))
        os.unlink(os.path.join(lab.dir, 'compilers/nvhpc/26.11/Linux_x86_64/26.11/comm_libs/12.9/hpcx/latest'))
        os.symlink('hpcx-2.50', os.path.join(lab.dir, 'compilers/nvhpc/26.11/Linux_x86_64/26.11/comm_libs/12.9/hpcx/latest'))
        os.makedirs(os.path.join(lab.dir, 'compilers/nvhpc/26.11/Linux_x86_64/26.11/comm_libs/13.4/hpcx/hpcx-2.50'))
        os.symlink('hpcx-2.50', os.path.join(lab.dir, 'compilers/nvhpc/26.11/Linux_x86_64/26.11/comm_libs/13.4/hpcx/latest'))
        cat = catalogue.Catalogue()
        nv = cat.compiler('nvhpc', '26.11')
        self.assertTrue(nv.entry.auto_variants)
        with self.assertRaises(Die):
            cat.compiler('nvhpc', '26.11-cuda13.4')     # not looked at yet
        install.discover_installed(cat, lab)
        self.assertEqual(nv.entry.variants, ['cuda12.9-hpcx2.20', 'cuda13.4'])
        self.assertEqual([(a, nv.entry.alias_targets[a]) for a in nv.entry.aliases],
                         [('cuda12.9', ''), ('cuda12.9-hpcx2.50', ''), ('cuda13.4-hpcx2.50', 'cuda13.4')])
        v = cat.compiler('nvhpc', '26.11-cuda13.4')
        self.assertEqual((v.entry.extra()['ETABLI_CUDA'], v.entry.extra()['ETABLI_SDK_MODULE']), ('13.4', 'nvhpc-hpcx-cuda13'))
        self.assertEqual(cat.compiler('nvhpc', '26.11-cuda12.9-hpcx2.20').entry.extra()['ETABLI_SDK_MODULE'],
                         'nvhpc-hpcx-2.20-cuda12')
        self.assertEqual(cat.compiler('nvhpc', '26.11-cuda13.4-hpcx2.50').module, 'nvhpc/26.11-cuda13.4')
        # the modulefiles, and the .modulerc, of a fresh catalogue (modules refresh)
        cat = catalogue.Catalogue()
        nv = cat.compiler('nvhpc', '26.11')
        self.assertEqual([x.module for x in install.usable_variants(cat, lab, nv)],
                         ['nvhpc/26.11-cuda12.9-hpcx2.20', 'nvhpc/26.11-cuda13.4'])
        modules.write(cat, lab, nv)
        for x in install.usable_variants(cat, lab, nv):
            modules.write(cat, lab, x)
        cat = catalogue.Catalogue()
        modules.write_aliases(cat, lab, 'nvhpc')
        rc = os.path.join(lab.dir, 'modulefiles', 'core', 'nvhpc', '.modulerc')
        self.assertEqual(read_text(rc).split('\n')[2:], ['module-alias nvhpc/26.11-cuda12.9 nvhpc/26.11',
                                                         'module-alias nvhpc/26.11-cuda12.9-hpcx2.50 nvhpc/26.11',
                                                         'module-alias nvhpc/26.11-cuda13.4-hpcx2.50 nvhpc/26.11-cuda13.4',
                                                         'module-version nvhpc/26.11 default', ''])
        # a site without CUDA 13 (V100)
        os.environ['ETABLI_CATALOGUE'] = self.write_file('v100.ini', '[nvhpc]\nvariants_exclude = cuda13*\n')
        cat = catalogue.Catalogue()
        nv = cat.compiler('nvhpc', '26.11')
        self.assertEqual([x.module for x in install.usable_variants(cat, lab, nv)], ['nvhpc/26.11-cuda12.9-hpcx2.20'])
        self.assertEqual(nv.entry.aliases, ['cuda12.9', 'cuda12.9-hpcx2.50'])
        # another version, other CUDA and HPC-X: other names, from its own install
        self.fake_nvhpc(lab, '27.1', {'nvhpc-hpcx-cuda12': ('12.9', 'hpcx-2.52'), 'nvhpc-hpcx-cuda13': ('13.6', 'hpcx-2.52')})
        del os.environ['ETABLI_CATALOGUE']
        cat = catalogue.Catalogue()
        install.discover_installed(cat, lab)
        n27 = cat.compiler('nvhpc', '27.1')
        self.assertEqual(n27.entry.variants, ['cuda13.6'])
        self.assertEqual(n27.entry.aliases, ['cuda12.9', 'cuda12.9-hpcx2.52', 'cuda13.6-hpcx2.52'])



class TestNative(TmpDir):

    def fake_modules(self, version):
        """A bash init script defining a module command that reports this version."""
        return self.write_file('init-%s.sh' % version,
                               'module () { [ "$1" = --version ] && echo "Modules Release %s (2026-01-01)" >&2; '
                               'return 0; }\n' % version)

    def test_module_version(self):
        self.assertEqual(native.module_version(self.fake_modules('5.7.0')), ('envmodules', '5.7.0'))
        lmod = self.write_file('lmod.sh', 'module () { echo "Modules based on Lua: Version 8.7.53  2024-10-12" >&2; }\n')
        self.assertEqual(native.module_version(lmod), ('lmod', '8.7.53'))
        self.assertIsNone(native.module_version(self.write_file('none.sh', 'true\n')))
        self.assertTrue(native.usable('envmodules', '4.5.2'))
        self.assertTrue(native.usable('lmod', '8.7'))
        self.assertFalse(native.usable('envmodules', '3.2.10'))

    def test_init_and_use(self):
        # without Apptainer: on the host
        cfg = self.cfg('[paths]\nroot = %s/root\ntmp = %s/tmp\n[run]\nhost_runtime = /nonexistent/apptainer\n'
                       % (self.tmp, self.tmp))
        with self.assertRaises(Die):
            native.init(cfg, 'old-native', self.fake_modules('3.2.10'))     # Environment Modules 3.2: refused
        init = self.fake_modules('5.7.0')
        native.init(cfg, 'test-native', init)
        lab = image.Label(cfg, 'test-native')
        self.assertTrue(lab.native)
        self.assertEqual(lab.native_info()['modules'], {'kind': 'envmodules', 'init': os.path.realpath(init),
                                                        'version': '5.7.0'})
        self.assertEqual(lab.modules_init(), os.path.realpath(init))
        self.assertIn('test-native', image.labels_installed(cfg))
        l2, rev, img = run.select(cfg, 'test-native')
        self.assertEqual((l2.name, rev, img), ('test-native', None, None))
        with self.assertRaises(Die):
            run.select(cfg, 'test-native', 'r1')
        rt = runtime.for_label(cfg, lab)
        self.assertIsInstance(rt, runtime.Native)
        self.assertEqual(rt.exec_argv(None, ['make', 'install'], binds=['/x'], pwd='/b', cleanenv=True),
                         ['/bin/sh', '-c', 'cd "$0" && exec "$@"', '/b', 'make', 'install'])
        os.environ['ETABLI_TEST_LEAK'] = 'x'
        env = rt.host_env(container={'A': '1'}, clean=True)
        self.assertNotIn('ETABLI_TEST_LEAK', env)
        self.assertEqual(env['A'], '1')
        self.assertEqual(env['PATH'], runtime.Native.CLEAN_PATH)
        self.assertEqual(rt.host_env(clean=False)['ETABLI_TEST_LEAK'], 'x')
        # the build environment sources the label's module command
        cat = catalogue.Catalogue(cfg)
        b = install.Build(cfg, cat, lab, cat.core_lib('ucx', '1.17.0'), None, None)
        text = b.env_script('/t.tgz')
        self.assertIn('export ETABLI_MODULES_INIT=%s\n' % os.path.realpath(init), text)
        self.assertIn('export ETABLI_NATIVE=1\n', text)
        self.assertIn('source "$ETABLI_MODULES_INIT"', text)
        self.assertEqual(b.argv(['true'])[:2], ['/bin/sh', '-c'])
        b.prepare('/t.tgz')
        info = json.loads(read_text(os.path.join(b.meta, 'info.json')))
        self.assertEqual((info['revision'], info['image']), ('native', None))
        # with Apptainer: the skeleton is built by init, the steps run in it, with the label's home
        home = os.path.join(self.tmp, 'home')
        os.makedirs(os.path.join(home, '.ssh'))
        os.environ['HOME'] = home
        fake = self.write_file('apptainer', '#!/bin/sh\ntouch "$3"\n')
        os.chmod(fake, 0o755)
        cfg = self.cfg('[paths]\nroot = %s/root\ntmp = %s/tmp\n[run]\nhost_runtime = %s\n' % (self.tmp, self.tmp, fake))
        lab = image.Label(cfg, 'test-native')
        native.init(cfg, 'test-native', init, force=True)
        self.assertEqual(len([f for f in os.listdir(os.path.join(lab.dir, 'host-root')) if f.endswith('.sif')]), 1)
        rt = runtime.for_label(cfg, lab)
        self.assertIsInstance(rt, runtime.HostRoot)
        b = install.Build(cfg, cat, lab, cat.core_lib('ucx', '1.17.0'), None, None)
        a = ' '.join(b.argv(['true']))
        self.assertTrue(a.startswith('%s exec --home %s --no-mount home,cwd --cleanenv --bind /' % (fake, home)), a)
        for spec in ('%s/test-native/.etabli/home:%s' % (home, home), '%s/.ssh:%s/.ssh' % (home, home), '%s/tmp' % self.tmp):
            self.assertIn(' --bind %s ' % spec, a)
        self.assertRegex(a, r'/host-root/host-root-[0-9a-f]{12}\.sif true$')
        self.assertIn('APPTAINERENV_USER', b.rt.host_env(container=b.container_env(), clean=True))
        # an existing native label is kept; an image label cannot become native
        native.init(cfg, 'test-native', self.fake_modules('5.6.0'))
        self.assertEqual(lab.native_info()['modules']['version'], '5.7.0')
        os.makedirs(os.path.join(cfg.root(), 'img', 'images'))
        with self.assertRaises(Die):
            native.init(cfg, 'img', init)

    def test_native_modulefiles(self):
        vars_sh = self.write_file('vars.sh', 'export PATH=/opt/x/bin:$PATH\nexport LD_LIBRARY_PATH=/opt/x/lib\n'
                                             'export CMPLR_ROOT="/opt/x y"\nunset HOME\n')
        t = 'set prefix %s\nsource-sh bash $prefix/vars.sh\nprereq ucx/1\nprepend-path --duplicates PATH /c\n' % self.tmp
        lmod = modules.native_text(t, 'lmod')
        self.assertIn('prepend-path PATH /opt/x/bin\n', lmod)
        self.assertIn('prepend-path LD_LIBRARY_PATH /opt/x/lib\n', lmod)   # created by the script: prepended
        self.assertIn('setenv CMPLR_ROOT {/opt/x y}\n', lmod)
        self.assertIn('unsetenv HOME\n', lmod)
        self.assertIn('depends-on ucx/1\n', lmod)
        self.assertIn('prepend-path PATH /c\n', lmod)
        self.assertNotIn('\nsource-sh', lmod)
        env5 = modules.native_text(t, 'envmodules')
        self.assertIn('prereq ucx/1\n', env5)
        self.assertIn('prepend-path --duplicates PATH /c\n', env5)
        self.assertNotIn('\nsource-sh', env5)
        self.assertTrue(os.path.isfile(vars_sh))
        with self.assertRaises(Die):
            modules.native_text('source-sh bash /nonexistent/vars.sh\n', 'lmod')
        self.write_file('args.sh', 'export ETABLI_TEST_ARG="$1"\n')
        t2 = 'set prefix %s\nsource-sh bash $prefix/args.sh --config=$prefix/x.cfg\n' % self.tmp
        self.assertIn('setenv ETABLI_TEST_ARG --config=%s/x.cfg\n' % self.tmp, modules.native_text(t2, 'lmod'))
        # written for a native label with Lmod
        cfg = self.cfg('[paths]\nroot = %s/root\ntmp = %s/tmp\n' % (self.tmp, self.tmp))
        # a fake Lmod: `module load` of the modulefile sourcing the SDK's makes the changes the SDK's would
        lmod_init = self.write_file('lmod.sh', r"""module ()
{
  case "$1" in
    --version) echo "Modules based on Lua: Version 8.7.53" >&2 ;;
    use) export MODULEPATH="$2${MODULEPATH:+:$MODULEPATH}" ;;
    load) grep -q "^source .*/nvhpc-hpcx-cuda12/26.11$" "$MODULEPATH/$2" || return 1
          [ "$LMOD_CACHED_LOADS" = no ] || return 1
          echo noise; echo NOISE=1 >&2
          export PATH=/sdk/hpcx/bin:/sdk/bin:$PATH NVHPC=/sdk _ModuleTable001_=x __LMOD_REF_COUNT_PATH=y
          export LOADEDMODULES=hpcx:etabli-source/1 MODULEPATH=/sdk/hpcx/modulefiles:$MODULEPATH ;;
    is-loaded) [ -n "$LOADEDMODULES" ] ;;
  esac
}
""")
        native.init(cfg, 'l-native', lmod_init)
        lab = image.Label(cfg, 'l-native')
        cat = catalogue.Catalogue(cfg)
        nv = cat.compiler('nvhpc', '26.11')
        sdk_module = os.path.join(install.prefix(lab, nv), 'modulefiles', 'nvhpc-hpcx-cuda12', '26.11')
        with self.assertRaises(Die):
            modules.write(cat, lab, nv)
        self.write_file(sdk_module, '#%Module\n')
        modules.write(cat, lab, nv)
        text = read_text(modules.path(lab, nv))
        self.assertNotIn('prepend-path --duplicates', text)
        self.assertNotIn('\nsource ', text)
        self.assertIn('\n# what loading %s does, computed when this modulefile was written\n'
                      'setenv NVHPC /sdk\nprepend-path PATH /sdk/hpcx/bin:/sdk/bin\n\n# default CUDA' % sdk_module, text)
        self.assertIn('\nprepend-path PATH $sdk/cuda/12.9/bin\n', text)
        # a modulefile that fails to load
        with self.assertRaises(Die):
            modules.native_text('source %s\n' % self.write_file('other', '#%Module\n'), 'lmod', lmod_init)
        nc = cat.libs_of(nv)[1]
        modules.write(cat, lab, nc)
        self.assertIn('prereq nvhpc\ndepends-on hdf5/1.14.6\n', read_text(modules.path(lab, nc)))

    def test_bash_env(self):
        """bash_env.sh: on the host, the host's module command is kept; etabli's own replaces it."""
        mp = os.path.join(self.tmp, 'mp')
        os.makedirs(mp)
        own = self.write_file('own.sh', 'module () { echo "own $*"; }\n')
        script = 'module () { echo "host $*"; }; source %s; module avail' % os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'etabli', 'data', 'bash_env.sh')
        base = {'PATH': '/usr/bin:/bin', 'ETABLI_NATIVE': '1', 'ETABLI_MODULES_INIT': own, 'ETABLI_MODULEPATH': mp}
        import subprocess
        out = subprocess.check_output(['bash', '-c', script], env=base, universal_newlines=True)
        self.assertEqual(out.split('\n')[:2], ['host use %s' % mp, 'host avail'])
        out = subprocess.check_output(['bash', '-c', script], env=dict(base, ETABLI_MODULES_OWN='1'),
                                      universal_newlines=True)
        self.assertEqual(out.split('\n')[:2], ['own use %s' % mp, 'own avail'])
        out = subprocess.check_output(['bash', '-c', 'source %s; module avail' % script.split('source ')[1].split(';')[0]],
                                      env=base, universal_newlines=True)
        self.assertEqual(out.split('\n')[:2], ['own use %s' % mp, 'own avail'])   # no host module: own

    def test_bash_env_host_modules(self):
        """bash_env.sh, native label with the host's module command: the host's modules are unloaded and their
        directories removed (host_modules = hide), or kept (keep)."""
        mp = os.path.join(self.tmp, 'mp')
        os.makedirs(mp)
        bash_env = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'etabli', 'data',
                                'bash_env.sh')
        host = ('module () { [ "$IFS" = $\' \\t\\n\' ] || { MODULEPATH=bad-IFS; return 1; }; echo "host $*"; case "$1 $2" in "unuse "*) MODULEPATH=$(echo ":$MODULEPATH:" | '
                'sed "s|:$2:|:|; s|^:||; s|:$||");; "use "*) MODULEPATH=$2${MODULEPATH:+:$MODULEPATH};; esac; }; ')
        script = host + 'source %s; echo "MODULEPATH=$MODULEPATH"' % bash_env
        base = {'PATH': '/usr/bin:/bin', 'ETABLI_NATIVE': '1', 'ETABLI_MODULEPATH': mp,
                'MODULEPATH': '/host/a:/host/b', 'ETABLI_MODULES_INIT': '/nonexistent'}
        import subprocess
        out = subprocess.check_output(['bash', '-c', script], env=base, universal_newlines=True).split('\n')
        self.assertEqual(out[:2], ['host use %s' % mp, 'MODULEPATH=%s' % mp])
        out = subprocess.check_output(['bash', '-c', script], env=dict(base, ETABLI_HOST_MODULES='keep'),
                                      universal_newlines=True).split('\n')
        self.assertEqual(out[:2], ['host use %s' % mp, 'MODULEPATH=%s:/host/a:/host/b' % mp])

    def test_ascii_locale(self):
        """No UTF-8 locale (Python 3.6 with LANG=C; the two PYTHON* variables do the same with a recent Python):
        site files are still read, and written out, as UTF-8."""
        import subprocess
        code = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        extra = os.path.join(self.tmp, 'extra.ini')
        with open(extra, 'wb') as f:
            f.write(u'[site]\n# \u00e9t\u00e9\ndescription = \u00e9tabli\n'.encode('utf-8'))
        env = dict(os.environ, LC_ALL='C', PYTHONCOERCECLOCALE='0', PYTHONUTF8='0', ETABLI_CONFIG=extra,
                   HPCPERM='/hpcperm', SCRATCH='/scratch')   # used by the ecmwf site
        env.pop('PYTHONIOENCODING', None)
        # without --site: the site is detected from the host's name, which reads all the site files
        for args in [[]] + [['--site', site] for site in sorted(config.site_files())]:
            p = subprocess.run([sys.executable, os.path.join(code, 'bin', 'etabli')] + args + ['config'],
                               env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(p.returncode, 0, p.stderr.decode('utf-8', 'replace'))
            self.assertIn(u'description = \u00e9tabli'.encode('utf-8'), p.stdout)


if __name__ == '__main__':
    unittest.main()
