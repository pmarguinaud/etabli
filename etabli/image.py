"""Images: build (r1 or add-only rN+1), install, upgrade, list, rollback.

Installed layout, below [paths] root:

    <label>/images/rN.sif            the image (read-only)
    <label>/images/rN.packages.txt   its dpkg manifest
    <label>/images/rN.def            its definition
    <label>/images/rN.json           sha256, labels, who installed it and when
    <label>/images/current -> rN.sif
"""

import configparser
import datetime
import getpass
import json
import os
import re
import shutil

from . import runtime
from .util import (CODE_DIR, Die, Lock, atomic_symlink, code_version, die, info, read_text,
                   sha256, warn, write_text)

IMAGE_DIR = os.path.join(CODE_DIR, 'image')

L_LABEL = 'etabli.label'
L_REVISION = 'etabli.revision'
L_SNAPSHOT = 'etabli.snapshot'
L_BASE = 'etabli.base'
L_PARENT = 'etabli.parent-sha256'
L_CODE = 'etabli.code-version'

MANIFEST = '/etabli/packages.txt'
ENV_FILE = '/.singularity.d/env/90-environment.sh'

# CA bundle variables set by the image's %environment: the runtime passes the host's environment, whose values
# (e.g. RHEL's /etc/pki/...) do not exist in the image; %environment is read after it, and overrides them
CA_FILE_VARS = ('SSL_CERT_FILE', 'CURL_CA_BUNDLE', 'REQUESTS_CA_BUNDLE', 'GIT_SSL_CAINFO')


# --- names --------------------------------------------------------------

def make_label(distro, release, snapshot):
    m = re.match(r'(\d{8})', snapshot)
    if not m:
        die('snapshot must start with YYYYMMDD: %r' % snapshot)
    return '%s-%s-%s' % (distro, release, m.group(1))


def rev_name(revision):
    """r1, r2, ...; None (a native label: no image) is 'native'."""
    return 'native' if revision is None else 'r%d' % revision


def parse_rev(name):
    m = re.match(r'^r(\d+)$', name)
    if not m:
        die('not a revision: %r (expected r1, r2, ...)' % name)
    return int(m.group(1))


# --- manifests ----------------------------------------------------------

def parse_manifest(text):
    """Set of (package, version, arch) from dpkg-query output."""
    entries = set()
    for line in text.splitlines():
        f = line.split('\t')
        if len(f) == 3:
            entries.add(tuple(f))
    return entries


def compare_manifests(old, new):
    """Return (added, problems): problems lists every old package removed or changed in new."""
    new_by_name = dict(((p, a), v) for p, v, a in new)
    old_names = set((p, a) for p, v, a in old)
    problems = []
    for p, v, a in sorted(old):
        nv = new_by_name.get((p, a))
        if nv is None:
            problems.append('%s:%s %s removed' % (p, a, v))
        elif nv != v:
            problems.append('%s:%s %s changed to %s' % (p, a, v, nv))
    added = sorted('%s:%s %s' % (p, a, v) for p, v, a in new if (p, a) not in old_names)
    return added, problems


def read_packages_list(path):
    pkgs = []
    for line in read_text(path).splitlines():
        line = line.split('#', 1)[0]
        pkgs += line.split()
    return pkgs


# --- build --------------------------------------------------------------

def _base_config():
    p = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=('#',))
    p.read(os.path.join(IMAGE_DIR, 'base.ini'), encoding='utf-8')
    try:
        return dict(p.items('image'))
    except configparser.NoSectionError:
        die('no [image] section in %s' % os.path.join(IMAGE_DIR, 'base.ini'))


def _params(values):
    from .util import quote
    return ''.join('%s=%s\n' % (k, quote([str(v)])) for k, v in sorted(values.items()))


def _env_lines(text):
    """The shell lines of a %environment (or of the 90-environment.sh made from it), without comments."""
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith('#') and line not in lines:
            lines.append(line)
    return lines


def _ca_lines(bundle):
    """%environment lines pointing the CA variables to the image's bundle (none if bundle is empty)."""
    if not bundle:
        return []
    lines = ['export %s=%s' % (v, bundle) for v in CA_FILE_VARS]
    lines.append('export SSL_CERT_DIR=%s' % os.path.dirname(bundle))
    return lines


def _environment(lines):
    return ('%environment\n' + ''.join('  %s\n' % ln for ln in lines) + '\n') if lines else ''


def _exported(line):
    m = re.match(r'^export\s+([A-Za-z_][A-Za-z0-9_]*)=', line)
    return m.group(1) if m else None


def build_certificates(cfg):
    """The files of [build] certificates: each must exist, except those written ?path (optional, skipped with a warning
    when missing: the same site file serves build machines with and without the site's certificates)."""
    found = []
    for c in cfg.getlist('build', 'certificates'):
        optional = c.startswith('?')
        if optional:
            c = c[1:]
        if os.path.isfile(c):
            found.append(c)
        elif optional:
            warn('[build] certificates: optional file not found, not added: %s' % c)
        else:
            die('[build] certificates: file not found: %s (write ?%s to make it optional)' % (c, c))
    return found


def build(cfg, parent=None, add=(), output=None, dry_run=False):
    rt = runtime.get(cfg)
    packages = read_packages_list(os.path.join(IMAGE_DIR, 'packages.list'))

    if parent:
        parent = os.path.realpath(parent)
        if not os.path.isfile(parent):
            die('parent image not found: %s' % parent)
        plabels = rt.labels(parent)
        if L_LABEL not in plabels:
            die('%s was not built by etabli (no %s label)' % (parent, L_LABEL))
        label = plabels[L_LABEL]
        revision = int(plabels[L_REVISION]) + 1
        present = set(p for p, v, a in parse_manifest(rt.read_file(parent, MANIFEST)))
        new = [p for p in packages if p not in present]
        new += [p for p in add if p not in present and p not in new]
        # the parent's environment plus the CA lines it lacks: SingularityCE appends a new %environment to the parent's
        # (its lines then appear twice, harmlessly), but a runtime that replaced it would lose them
        try:
            env_old = _env_lines(rt.read_file(parent, ENV_FILE))
        except Die:
            env_old = []
        have = set(_exported(ln) for ln in env_old)
        env_add = [ln for ln in _ca_lines(_base_config().get('ca_bundle', '')) if _exported(ln) not in have]
        if not new and not env_add:
            die('nothing to add: every package of image/packages.list and the CA variables are already in %s'
                % parent)
        info('parent %s %s; packages to add: %s' % (label, rev_name(revision - 1), ' '.join(new) or 'none'))
        if env_add:
            info('environment to add: %s' % '; '.join(env_add))
        parent_sha = sha256(parent)
        labels = {
            L_LABEL: label,
            L_REVISION: str(revision),
            L_SNAPSHOT: plabels.get(L_SNAPSHOT, ''),
            L_BASE: plabels.get(L_BASE, ''),
            L_PARENT: parent_sha,
            L_CODE: code_version(),
        }
        params = {'REVISION': revision, 'ADD_PACKAGES': ' '.join(new)}
        header = 'Bootstrap: localimage\nFrom: %s\n' % parent
        post = 'post-add.sh'
        certificates = []
        environment = _environment(env_old + env_add) if env_add else ''
    else:
        if add:
            die('--add is only for upgrades (with --from); for r1, edit image/packages.list')
        base = _base_config()
        for k in ('distro', 'release', 'codename', 'snapshot', 'base'):
            if not base.get(k):
                die('image/base.ini: %s is not set' % k)
        label = make_label(base['distro'], base['release'], base['snapshot'])
        revision = 1
        labels = {
            L_LABEL: label,
            L_REVISION: '1',
            L_SNAPSHOT: base['snapshot'],
            L_BASE: base['base'],
            L_CODE: code_version(),
        }
        params = {
            'REVISION': 1,
            'SNAPSHOT': base['snapshot'],
            'CODENAME': base['codename'],
            'TIMEZONE': base.get('timezone', 'UTC'),
            'LOCALE': base.get('locale', ''),
        }
        header = 'Bootstrap: docker\nFrom: %s\n' % base['base']
        post = 'post-r1.sh'
        certificates = build_certificates(cfg)
        info('certificates added to the image: %s' % (' '.join(certificates) or 'none (Ubuntu\'s public roots only)'))
        lines = []
        if base.get('locale'):
            lines += ['export LANG=%s' % base['locale'], 'export LC_ALL=%s' % base['locale']]
        environment = _environment(lines + _ca_lines(base.get('ca_bundle', '')))

    output = os.path.abspath(output or '.')
    if os.path.isdir(output):
        output = os.path.join(output, '%s-%s%s' % (label, rev_name(revision), rt.image_suffix))
    if os.path.exists(output):
        die('output exists: %s' % output)

    work = os.path.join(cfg.tmp(), 'image-build-%s-%s' % (label, rev_name(revision)))
    payload = os.path.join(work, 'payload')
    if os.path.isdir(work):
        shutil.rmtree(work)
    os.makedirs(payload)

    files = ['  %s /etabli/build\n' % payload]
    for c in certificates:
        files.append('  %s /usr/local/share/ca-certificates/%s\n' % (os.path.abspath(c), os.path.basename(c)))

    definition = (header + '\n%files\n' + ''.join(files) + '\n%post\n  bash /etabli/build/' + post + '\n\n'
                  + environment
                  + '%labels\n' + ''.join('  %s %s\n' % kv for kv in sorted(labels.items())))

    for f in (post, 'finish.sh', 'packages.list'):
        shutil.copy(os.path.join(IMAGE_DIR, f), payload)
    write_text(os.path.join(payload, 'params.sh'), _params(params))
    write_text(os.path.join(payload, 'image.def'), definition)
    defpath = os.path.join(work, 'image.def')
    write_text(defpath, definition)

    if dry_run:
        print(definition)
        info('dry run: definition in %s, nothing built' % defpath)
        return None

    info('building %s %s -> %s' % (label, rev_name(revision), output))
    rt.build(defpath, output + '.partial', tmpdir=work, proxy=cfg.get('build', 'proxy', ''))
    os.replace(output + '.partial', output)
    shutil.rmtree(work, ignore_errors=True)
    info('built %s' % output)
    print('%s  %s' % (sha256(output), output))
    return output


# --- installed images ---------------------------------------------------

class Label(object):
    """An installed label below [paths] root."""

    def __init__(self, cfg, name):
        self.cfg = cfg
        self.name = name
        self.dir = os.path.join(cfg.root(), name)
        self.images = os.path.join(self.dir, 'images')
        self.current_link = os.path.join(self.images, 'current')
        # a native label (etabli native init) builds and runs on the host system, without an image
        self.native_file = os.path.join(self.dir, 'native.json')

    @property
    def native(self):
        return os.path.isfile(self.native_file)

    def native_info(self):
        return json.loads(read_text(self.native_file)) if self.native else {}

    def modules_init(self):
        """The bash init script of the module command used with this label."""
        if self.native:
            return self.native_info()['modules']['init']
        return '/usr/share/modules/init/bash'

    def lock(self):
        return Lock(os.path.join(self.dir, '.lock'), 'label %s' % self.name)

    def path(self, revision, ext='.sif'):
        return os.path.join(self.images, rev_name(revision) + ext)

    def revisions(self):
        revs = []
        if os.path.isdir(self.images):
            for f in os.listdir(self.images):
                m = re.match(r'^r(\d+)\.sif$', f)
                if m:
                    revs.append(int(m.group(1)))
        return sorted(revs)

    def current(self):
        """Current revision number, or None."""
        if not os.path.islink(self.current_link):
            return None
        target = os.readlink(self.current_link)
        m = re.match(r'^r(\d+)\.sif$', os.path.basename(target))
        if not m:
            die('%s points to an unexpected file: %s' % (self.current_link, target))
        return int(m.group(1))

    def record(self, revision):
        p = self.path(revision, '.json')
        if not os.path.isfile(p):
            return {}
        return json.loads(read_text(p))


def labels_installed(cfg):
    root = cfg.root()
    if not os.path.isdir(root):
        return []
    return sorted(d for d in os.listdir(root)
                  if os.path.isdir(os.path.join(root, d, 'images')) or os.path.isfile(os.path.join(root, d, 'native.json')))


def _copy_in(rt, cfg, lab, image, labels, revision):
    """Copy image into lab as revision; return its sha256. Idempotent for identical files."""
    src_sha = sha256(image)
    dest = lab.path(revision)
    if os.path.exists(dest):
        rec = lab.record(revision)
        if rec.get('sha256') == src_sha:
            info('%s %s already installed (same sha256)' % (lab.name, rev_name(revision)))
            return src_sha
        die('%s %s is already installed with another content (%s)' % (lab.name, rev_name(revision), dest))

    os.makedirs(lab.images, exist_ok=True)
    tmp = dest + '.partial'
    info('copying %s -> %s' % (image, dest))
    shutil.copyfile(image, tmp)
    if sha256(tmp) != src_sha:
        os.unlink(tmp)
        die('copy of %s is corrupt (sha256 mismatch)' % image)
    os.chmod(tmp, 0o444)

    write_text(lab.path(revision, '.packages.txt'), rt.read_file(image, MANIFEST), 0o444)
    try:
        definition = rt.read_file(image, '/etabli/defs/%s.def' % rev_name(revision))
    except Exception:
        definition = ''
    write_text(lab.path(revision, '.def'), definition, 0o444)
    rec = {
        'label': lab.name,
        'revision': revision,
        'sha256': src_sha,
        'labels': labels,
        'source': os.path.abspath(image),
        'installed_by': getpass.getuser(),
        'installed_at': datetime.datetime.now().isoformat(timespec='seconds'),
        'code_version': code_version(),
    }
    write_text(lab.path(revision, '.json'), json.dumps(rec, indent=2, sort_keys=True) + '\n', 0o444)
    os.replace(tmp, dest)
    return src_sha


def _read_labels(rt, image):
    if not os.path.isfile(image):
        die('image not found: %s' % image)
    labels = rt.labels(image)
    for k in (L_LABEL, L_REVISION):
        if k not in labels:
            die('%s was not built by etabli (no %s label)' % (image, k))
    return labels


def install(cfg, image):
    rt = runtime.get(cfg)
    labels = _read_labels(rt, image)
    lab = Label(cfg, labels[L_LABEL])
    revision = int(labels[L_REVISION])
    os.makedirs(lab.dir, exist_ok=True)
    with lab.lock():
        cur = lab.current()
        if cur is not None:
            if cur == revision and lab.record(cur).get('sha256') == sha256(image):
                info('%s %s is already installed and current' % (lab.name, rev_name(revision)))
                return
            die('label %s is already installed (current: %s); use `etabli image upgrade`'
                % (lab.name, rev_name(cur)))
        _copy_in(rt, cfg, lab, image, labels, revision)
        atomic_symlink(rev_name(revision) + '.sif', lab.current_link)
    info('installed %s %s (current)' % (lab.name, rev_name(revision)))


def upgrade(cfg, image):
    rt = runtime.get(cfg)
    labels = _read_labels(rt, image)
    lab = Label(cfg, labels[L_LABEL])
    revision = int(labels[L_REVISION])
    with lab.lock():
        cur = lab.current()
        if cur is None:
            die('label %s is not installed here; use `etabli image install`' % lab.name)
        if revision != cur + 1:
            die('%s is revision %s, but current is %s: an upgrade must be %s'
                % (image, rev_name(revision), rev_name(cur), rev_name(cur + 1)))
        cur_sha = lab.record(cur).get('sha256')
        if labels.get(L_PARENT) != cur_sha:
            die('%s was not built from the current revision %s\n  parent sha256:  %s\n  current sha256: %s'
                % (image, rev_name(cur), labels.get(L_PARENT), cur_sha))
        old = parse_manifest(read_text(lab.path(cur, '.packages.txt')))
        new = parse_manifest(rt.read_file(image, MANIFEST))
        added, problems = compare_manifests(old, new)
        if problems:
            die('%s does not only add packages to %s:\n  %s'
                % (image, rev_name(cur), '\n  '.join(problems)))
        info('%d package(s) added: %s' % (len(added), ', '.join(added) or 'none'))
        _copy_in(rt, cfg, lab, image, labels, revision)
        atomic_symlink(rev_name(revision) + '.sif', lab.current_link)
    info('upgraded %s: %s -> %s (current)' % (lab.name, rev_name(cur), rev_name(revision)))
    return lab.name


def list_images(cfg):
    names = labels_installed(cfg)
    if not names:
        info('no image installed in %s' % cfg.root())
        return
    for name in names:
        lab = Label(cfg, name)
        if lab.native:
            print('%s  (native: no image)' % name)
            continue
        cur = lab.current()
        print(name)
        for r in lab.revisions():
            rec = lab.record(r)
            print('  %s %-4s sha256 %s  %s by %s' % (
                '*' if r == cur else ' ', rev_name(r), rec.get('sha256', '?'),
                rec.get('installed_at', '?'), rec.get('installed_by', '?')))


def rollback(cfg, name, rev):
    lab = Label(cfg, name)
    revision = parse_rev(rev)
    if not os.path.isfile(lab.path(revision)):
        die('%s %s is not installed' % (name, rev))
    with lab.lock():
        cur = lab.current()
        atomic_symlink(rev_name(revision) + '.sif', lab.current_link)
    if cur is not None and revision < cur:
        warn('anything built with %s that uses packages added after %s may not run' % (rev_name(cur), rev))
    info('%s: current is now %s (was %s)' % (name, rev, rev_name(cur) if cur else 'none'))
