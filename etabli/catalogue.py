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

from .util import CODE_DIR, die

CATALOGUE = os.path.join(CODE_DIR, 'etc', 'catalogue.ini')
RECIPES = os.path.join(CODE_DIR, 'recipes')

# keys with a meaning for etabli itself; the others are passed to the recipe as ETABLI_<KEY>
KNOWN_KEYS = ('kind', 'scope', 'url', 'file', 'sha256', 'recipe', 'libs', 'requires', 'disk')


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

    def __init__(self, section, values):
        parts = section.split()
        if len(parts) != 2:
            die('catalogue: section [%s] must be [<name> <version>]' % section)
        self.name, self.version = parts
        self.values = dict(values)
        self.kind = self.values.get('kind', '')
        if self.kind not in ('compiler', 'lib'):
            die('catalogue: [%s] kind must be compiler or lib' % section)
        self.scope = self.values.get('scope', 'compiler')
        if self.kind == 'lib' and self.scope not in ('core', 'compiler'):
            die('catalogue: [%s] scope must be core or compiler' % section)
        self.url = self.values.get('url', '')
        if not self.url:
            die('catalogue: [%s] has no url' % section)
        self.file = self.values.get('file') or self.url.rstrip('/').split('/')[-1]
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

    def __init__(self, path=None):
        self.path = path or os.environ.get('ETABLI_CATALOGUE') or CATALOGUE
        p = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=('#', ';'))
        if not p.read(self.path):
            die('cannot read the catalogue %s' % self.path)
        self.entries = {}
        for s in p.sections():
            e = Entry(s, p.items(s))
            self.entries[(e.name, e.version)] = e

    def entry(self, name, version):
        e = self.entries.get((name, version))
        if e is None:
            known = sorted(v for (n, v) in self.entries if n == name)
            if known:
                die('%s %s is not in the catalogue (known versions: %s)' % (name, version, ', '.join(known)))
            die('%s is not in the catalogue %s' % (name, self.path))
        return e

    def compiler_names(self):
        return sorted(set(n for (n, v), e in self.entries.items() if e.kind == 'compiler'))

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
