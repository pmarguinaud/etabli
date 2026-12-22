"""The versions catalogue (etc/catalogue.ini) and the components it describes.

A component is one thing installed below a label directory:

    compilers/<name>/<version>                 a compiler          id: compilers/nvhpc/26.9
    libs/core/<name>/<version>                 a core library      id: libs/core/ucx/1.17.0
    libs/<compiler>-<version>/<name>/<version> a compiler library  id: libs/nvhpc-26.9/hdf5/1.14.6

Its modulefile is modulefiles/<module dir>/<name>/<version>, where the module dir is core for compilers and
core libraries, and <compiler>-<version> for the libraries built with a compiler.

A compiler variant is another module of an installed compiler, with other settings (nvhpc/26.11-cuda13.4: the CUDA 13
of the SDK installed as nvhpc/26.11). It installs nothing: its id is the compiler's, and its libraries are the
compiler's (libs/nvhpc-26.11/...; built with neither MPI nor CUDA, they do not depend on the settings of a variant). A compiler alias is another name of the compiler's own module (nvhpc/26.11-cuda12.9 is
nvhpc/26.11): the same environment and libraries.
"""

import configparser
import os
import re

from .util import CODE_DIR, Die, die, open_text

CATALOGUE = os.path.join(CODE_DIR, 'etc', 'catalogue.ini')
RECIPES = os.path.join(CODE_DIR, 'recipes')

# keys with a meaning for etabli itself; the others are passed to the recipe as ETABLI_<KEY>
KNOWN_KEYS = ('kind', 'scope', 'url', 'file', 'index', 'pattern', 'sha256', 'recipe', 'libs', 'requires', 'disk',
              'variants', 'aliases', 'variants_exclude')
# variant.<name> = key=value ...: the settings of a compiler variant
VARIANT_KEY = 'variant.'
# a variant or alias name: words of letters, digits, _ and ., joined by - (cuda12.9-hpcx2.20)
VARIANT_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_.]*(-[A-Za-z0-9_.]+)*$')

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
        # the version installed: the compiler's, for a variant
        self.install_version = entry.base or self.version
        if self.kind == 'compiler':
            self.id = 'compilers/%s/%s' % (self.name, self.install_version)
            self.module_dir = 'core'
        elif compiler is None:
            self.id = 'libs/core/%s/%s' % (self.name, self.version)
            self.module_dir = 'core'
        else:
            # the libraries of a variant are those of its compiler
            self.id = 'libs/%s/%s/%s' % (compiler.libs_tag, self.name, self.version)
            self.module_dir = compiler.libs_tag

    @property
    def tag(self):
        """<name>-<version>: the directory of a compiler's libraries and modulefiles."""
        return '%s-%s' % (self.name, self.version)

    @property
    def libs_tag(self):
        """<name>-<installed version>: the directory of a compiler's libraries, shared by its variants."""
        return '%s-%s' % (self.name, self.install_version)

    @property
    def module(self):
        return '%s/%s' % (self.name, self.version)

    def __repr__(self):
        return self.id


class Entry(object):
    """One section of the catalogue."""

    def __init__(self, name, version, values, pinned=True):
        section = '%s %s' % (name, version)
        self.base = None                  # for a variant: the version of the compiler it is a variant of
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
        self.variants = self.values.get('variants', '').split()
        # variants = auto: found in the installed compiler (modules.discover_variants), less those matching
        # variants_exclude (patterns with * and ?)
        self.auto_variants = 'auto' in self.variants
        self.variants = [v for v in self.variants if v != 'auto']
        self.variants_exclude = self.values.get('variants_exclude', '').split()
        self.found = {}                   # variant -> settings, for variants found in the install
        self.discovered = False
        # aliases: <alias> names the compiler's own module, <alias>=<variant> a variant (ignored without the variant)
        self.alias_targets = {}
        for item in self.values.get('aliases', '').split():
            a, sep, t = item.partition('=')
            if (not VARIANT_RE.match(a)) or (a in self.variants) or (sep and not VARIANT_RE.match(t)):
                die('catalogue: [%s] alias %r: <alias> or <alias>=<variant>, names of letters, digits, _ and . joined '
                    'by -, an alias not a variant' % (section, item))
            if (not sep) or (t in self.variants):
                self.alias_targets[a] = t
        self.aliases = [a for a in (i.partition('=')[0] for i in self.values.get('aliases', '').split())
                        if a in self.alias_targets]
        if (self.variants or self.aliases) and self.kind != 'compiler':
            die('catalogue: [%s] only a compiler has variants and aliases' % section)
        for v in self.variants:
            if not VARIANT_RE.match(v):
                die('catalogue: [%s] variant %r: letters, digits, _ and . joined by -' % (section, v))
            self.variant_values(v)
        try:
            self.disk = float(self.values.get('disk', '0') or 0)
        except ValueError:
            die('catalogue: [%s] disk must be a number of GB' % section)

    def add_found(self, variants, aliases):
        """Variants ((name, settings)) and aliases ((alias, variant or '')) found in the installed compiler."""
        import fnmatch
        for n, values in variants:
            if (n in self.variants) or any(fnmatch.fnmatchcase(n, p) for p in self.variants_exclude):
                continue
            self.variants.append(n)
            self.found[n] = dict(values)
        for a, t in aliases:
            if (a in self.alias_targets) or (a in self.variants) or (t and (t not in self.variants)):
                continue
            self.alias_targets[a] = t
            self.aliases.append(a)

    def variant_values(self, variant):
        """The settings of a variant: variant.<variant> = key=value ..., or those found in the install."""
        if variant in self.found:
            return dict(self.found[variant])
        section = '%s %s' % (self.name, self.version)
        text = self.values.get(VARIANT_KEY + variant)
        if text is None:
            die('catalogue: [%s] variant %s: no %s%s = key=value ...' % (section, variant, VARIANT_KEY, variant))
        out = {}
        for item in text.split():
            k, sep, v = item.partition('=')
            if (not sep) or (not k) or (k in KNOWN_KEYS) or k.startswith(VARIANT_KEY):
                die('catalogue: [%s] %s%s: %r is not a key=value of a setting' % (section, VARIANT_KEY, variant, item))
            out[k] = v
        return out

    def extra(self):
        """Recipe variables: ETABLI_<KEY> for the keys etabli does not use itself."""
        return dict(('ETABLI_' + k.upper().replace('-', '_'), v)
                    for k, v in self.values.items() if (k not in KNOWN_KEYS) and not k.startswith(VARIANT_KEY))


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
                with open_text(f) as fh:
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
        e = self._variant(name, version)
        if e is not None:
            self.entries[(name, version)] = e
            return e
        if name in self.templates():
            e = self.entries[(name, version)] = self._make(name, version, False)
            return e
        known = sorted(v for (n, v) in self.sections if n == name)
        if known:
            die('%s %s is not in the catalogue (known versions: %s)' % (name, version, ', '.join(known)))
        die('%s is not in the catalogue %s' % (name, self.path))

    def _variant(self, name, version):
        """<version>-<variant>, if <version> is a compiler with this variant: its Entry, else None."""
        # a variant name may have - in it: each - in turn, from the left, ends the version of the compiler
        refused = None
        for i in [i for i, c in enumerate(version) if c == '-']:
            base, variant = version[:i], version[i + 1:]
            if not (base and VARIANT_RE.match(variant)):
                continue
            if not (((name, base) in self.sections) or (name in self.templates())):
                continue
            try:
                b = self.entry(name, base)
            except Die:
                continue
            if variant in b.aliases:
                t = b.alias_targets[variant]
                return self.entry(name, '%s-%s' % (base, t)) if t else b
            if variant in b.variants:
                break
            if b.variants or b.aliases or b.auto_variants:
                refused = refused or (base, variant, b)
        else:
            if refused:
                base, variant, b = refused
                if b.auto_variants and not b.discovered:
                    die('%s %s-%s: the variants of %s %s are found in its install, which is not there'
                        % (name, base, variant, name, base))
                die('%s %s has no variant %s (variants: %s)' % (name, base, variant, ' '.join(b.variants + b.aliases)))
            return None
        values = dict(b.values)
        values.update(b.variant_values(variant))
        for k in list(values):
            if (k in ('variants', 'aliases')) or k.startswith(VARIANT_KEY):
                del values[k]
        e = Entry(name, base, values, b.pinned)
        e.version, e.base = version, base
        return e

    def variants(self, comp):
        """The variants of compiler comp, as Components."""
        return [self.compiler(comp.name, '%s-%s' % (comp.version, v)) for v in comp.entry.variants]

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
