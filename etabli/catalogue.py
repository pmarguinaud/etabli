"""The versions catalogue (etc/catalogue.ini) and the components it describes.

A component is one thing installed below a label directory:

    compilers/<name>/<version>                 a compiler          id: compilers/nvhpc/26.9
    libs/core/<name>/<version>                 a core library      id: libs/core/ucx/1.17.0
    libs/<compiler>-<version>/<name>/<version> a compiler library  id: libs/nvhpc-26.9/hdf5/1.14.6

Its modulefile is modulefiles/<module dir>/<name>/<version>, where the module dir is core for compilers and
core libraries, and <compiler>-<version> for the libraries built with a compiler.
"""

import configparser
import os
import re

from .util import CODE_DIR, die

CATALOGUE = os.path.join(CODE_DIR, 'etc', 'catalogue.ini')
RECIPES = os.path.join(CODE_DIR, 'recipes')

# keys with a meaning for etabli itself; the others are passed to the recipe as ETABLI_<KEY>
KNOWN_KEYS = ('kind', 'scope', 'url', 'file', 'index', 'pattern', 'sha256', 'recipe', 'libs', 'requires', 'disk')

# versions are used in paths and module names
VERSION_RE = re.compile(r'^[0-9][0-9A-Za-z.+_-]*$')
VAR_RE = re.compile(r'\$\{([^}]*)\}')


def version_vars(version):
    """Variables of url and file templates: 26.11 -> major 26, minor 11, patch '', nodot 2611, under 26_11."""
    parts = version.split('.')
    return {
        'version': version,
        'major': parts[0],
        'minor': parts[1] if len(parts) > 1 else '',
        'patch': parts[2] if len(parts) > 2 else '',
        'nodot': version.replace('.', ''),
        'under': version.replace('.', '_'),
    }


def expand(text, version, where):
    v = version_vars(version)

    def sub(m):
        if m.group(1) not in v:
            die('catalogue: [%s] unknown variable ${%s} (known: %s)' % (where, m.group(1), ', '.join(sorted(v))))
        return v[m.group(1)]
    return VAR_RE.sub(sub, text)


def catalogue_files(cfg=None):
    """The shipped catalogue, then <root>/catalogue.ini, then the ETABLI_CATALOGUE files: later ones win, key by key."""
    files = [CATALOGUE]
    root = cfg.get('paths', 'root', '') if cfg is not None else ''
    if root and os.path.isfile(os.path.join(root, 'catalogue.ini')):
        files.append(os.path.join(root, 'catalogue.ini'))
    for extra in os.environ.get('ETABLI_CATALOGUE', '').split(':'):
        if extra:
            if not os.path.isfile(extra):
                die('ETABLI_CATALOGUE file not found: %s' % extra)
            files.append(extra)
    return files


class Component(object):

    def __init__(self, entry, compiler=None):
        self.entry = entry
        self.name = entry.name
        self.version = entry.version
        self.kind = entry.kind
        self.compiler = compiler          # Component of the compiler, for per-compiler libraries
        self.requires = []                # Components, filled by the catalogue
        if self.kind == 'compiler':
            self.id = 'compilers/%s/%s' % (self.name, self.version)
            self.module_dir = 'core'
        elif compiler is None:
            self.id = 'libs/core/%s/%s' % (self.name, self.version)
            self.module_dir = 'core'
        else:
            self.id = 'libs/%s/%s/%s' % (compiler.tag, self.name, self.version)
            self.module_dir = compiler.tag

    @property
    def tag(self):
        """<name>-<version>: the directory of a compiler's libraries and modulefiles."""
        return '%s-%s' % (self.name, self.version)

    @property
    def module(self):
        return '%s/%s' % (self.name, self.version)

    def __repr__(self):
        return self.id


class Entry(object):
    """One section of the catalogue."""

    def __init__(self, name, version, values, pinned=True):
        section = '%s %s' % (name, version)
        if not VERSION_RE.match(version):
            die('catalogue: [%s] is not a valid version' % section)
        self.name, self.version = name, version
        self.pinned = pinned              # False: made from the url template of [name]
        self.values = dict(values)
        self.kind = self.values.get('kind', '')
        # tool: used by etabli itself (Environment Modules for native labels), not a component of a label
        if self.kind not in ('compiler', 'lib', 'tool'):
            die('catalogue: [%s] kind must be compiler, lib or tool' % section)
        self.scope = self.values.get('scope', 'compiler')
        if self.kind == 'lib' and self.scope not in ('core', 'compiler'):
            die('catalogue: [%s] scope must be core or compiler' % section)
        self.url = expand(self.values.get('url', ''), version, section)
        # without url: the one file of the directory listing <index> whose name matches <pattern>,
        # found when the file is fetched (install.resolve)
        self.index = expand(self.values.get('index', ''), version, section)
        self.pattern = expand(self.values.get('pattern', ''), version, section)
        if self.url:
            self.file = expand(self.values.get('file', ''), version, section) or self.url.rstrip('/').split('/')[-1]
        elif self.index and self.pattern:
            if '/' in self.pattern:
                die('catalogue: [%s] pattern is a file name, without /' % section)
            self.file = None
        else:
            die('catalogue: [%s] has no url (nor index and pattern)' % section)
        self.sha256 = self.values.get('sha256', '').strip().lower()
        recipe = self.values.get('recipe', self.name)
        # a name in recipes/, or a path (for testing a recipe outside the code release)
        self.recipe = recipe if '/' in recipe else os.path.join(RECIPES, recipe + '.sh')
        self.libs = self.values.get('libs', '').split()
        self.requires = self.values.get('requires', '').split()
        try:
            self.disk = float(self.values.get('disk', '0') or 0)
        except ValueError:
            die('catalogue: [%s] disk must be a number of GB' % section)

    def extra(self):
        """Recipe variables: ETABLI_<KEY> for the keys etabli does not use itself."""
        return dict(('ETABLI_' + k.upper().replace('-', '_'), v)
                    for k, v in self.values.items() if k not in KNOWN_KEYS)


class Catalogue(object):
    """[name version] sections describe one version. A [name] section gives defaults for all the versions of name;
    if its url (and file) use ${version}, ${major}, ..., any version can be installed without a section of its own;
    the same if it has an index (a directory listing) and a pattern using them."""

    def __init__(self, cfg=None):
        self.files = catalogue_files(cfg)
        self.path = ' + '.join(self.files)
        p = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=('#', ';'))
        for f in self.files:
            try:
                with open(f) as fh:
                    p.read_file(fh, f)
            except (OSError, configparser.Error) as e:
                die('cannot read the catalogue %s: %s' % (f, e))
        self.products = {}                # name -> defaults
        self.sections = {}                # (name, version) -> values
        for s in p.sections():
            parts = s.split()
            if len(parts) == 1:
                d = dict(p.items(s))
                if 'sha256' in d:
                    die('catalogue: [%s] sha256 belongs to a [%s <version>] section' % (s, s))
                self.products[s] = d
            elif len(parts) == 2:
                self.sections[tuple(parts)] = dict(p.items(s))
            else:
                die('catalogue: section [%s] must be [<name>] or [<name> <version>]' % s)
        self.entries = {}                 # pinned versions, and template versions already asked for
        for (n, v) in self.sections:
            self.entries[(n, v)] = self._make(n, v, True)

    def _make(self, name, version, pinned):
        values = dict(self.products.get(name, {}))
        values.update(self.sections.get((name, version), {}))
        return Entry(name, version, values, pinned)

    def templates(self):
        """Products whose url, or index pattern, is a template: name -> defaults."""
        return dict((n, d) for n, d in self.products.items()
                    if VAR_RE.search(d.get('url', '')) or (d.get('index') and VAR_RE.search(d.get('pattern', ''))))

    def entry(self, name, version):
        e = self.entries.get((name, version))
        if e is not None:
            return e
        if name in self.templates():
            e = self.entries[(name, version)] = self._make(name, version, False)
            return e
        known = sorted(v for (n, v) in self.sections if n == name)
        if known:
            die('%s %s is not in the catalogue (known versions: %s)' % (name, version, ', '.join(known)))
        die('%s is not in the catalogue %s' % (name, self.path))

    def compiler_names(self):
        names = set(n for (n, v), e in self.entries.items() if e.kind == 'compiler')
        names.update(n for n, d in self.products.items() if d.get('kind') == 'compiler')
        return sorted(names)

    def parse_spec(self, spec):
        """'name/version' -> Entry."""
        if spec.count('/') != 1:
            die('expected <name>/<version>, got %r' % spec)
        return self.entry(*spec.split('/'))

    # --- resolution -------------------------------------------------------

    def compiler(self, name, version):
        e = self.entry(name, version)
        if e.kind != 'compiler':
            die('%s/%s is not a compiler' % (name, version))
        return Component(e)

    def libs_of(self, comp, only=None):
        """The libraries of compiler comp, dependencies first. only: restrict to these names (+ their requirements)."""
        listed = {}
        for spec in comp.entry.libs:
            e = self.parse_spec(spec)
            if e.kind != 'lib':
                die('catalogue: %s lists %s, which is not a library' % (comp.module, spec))
            listed[e.name] = e
        made = {}

        def make(name, chain):
            if name in made:
                return made[name]
            if name in chain:
                die('catalogue: circular requirement: %s' % ' -> '.join(chain + [name]))
            e = listed.get(name)
            if e is None:
                die('catalogue: %s requires %s, which is not in the libs of %s'
                    % (chain[-1] if chain else '?', name, comp.module))
            c = Component(e, None if e.scope == 'core' else comp)
            if e.scope == 'core' and e.requires:
                die('catalogue: core library %s cannot have requirements' % c.module)
            c.requires = [make(r, chain + [name]) for r in e.requires]
            made[name] = c
            order.append(c)
            return c

        order = []
        names = only if only else [self.parse_spec(s).name for s in comp.entry.libs]
        for n in names:
            if n not in listed:
                die('%s is not in the libs of %s (%s)' % (n, comp.module, ' '.join(comp.entry.libs)))
            make(n, [])
        return order

    def core_lib(self, name, version):
        e = self.entry(name, version)
        if e.kind != 'lib' or e.scope != 'core':
            die('%s/%s is not a core library: give the compiler instead (e.g. etabli libs install nvhpc/26.9)'
                % (name, version))
        if e.requires:
            die('catalogue: core library %s/%s cannot have requirements' % (name, version))
        return Component(e)
