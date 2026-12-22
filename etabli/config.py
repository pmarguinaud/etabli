"""Site configuration: etc/sites/default.ini, then the site file, then ETABLI_CONFIG files.

Values may refer to other values with ${option} (same section), ${section:option},
and to environment variables with ${env:NAME}.
"""

import configparser
import fnmatch
import glob
import os
import socket

from .util import CODE_DIR, die, open_text

SITES_DIR = os.path.join(CODE_DIR, 'etc', 'sites')


def _parser():
    p = configparser.ConfigParser(interpolation=configparser.ExtendedInterpolation(),
                                  inline_comment_prefixes=('#', ';'))
    # ${env:NAME}; '$' must be doubled to survive interpolation.
    # Option names are case-insensitive: when two variables differ only by case
    # (TMPDIR and tmpdir on Belenos), the upper-case one wins.
    env = {}
    for k in sorted(os.environ, key=lambda k: k == k.upper()):
        env[k.lower()] = os.environ[k].replace('$', '$$')
    p.read_dict({'env': env})
    return p


def _hostnames():
    names = set()
    for n in (socket.gethostname(), socket.getfqdn()):
        if n:
            names.add(n)
            names.add(n.split('.')[0])
    return names


def site_files():
    return dict((os.path.basename(f)[:-4], f)
                for f in sorted(glob.glob(os.path.join(SITES_DIR, '*.ini')))
                if os.path.basename(f) != 'default.ini')


def detect_site():
    """The site whose [site] hosts patterns match this host name, or None."""
    names = _hostnames()
    for site, path in site_files().items():
        p = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=('#', ';'))
        p.read(path, encoding='utf-8')
        patterns = p.get('site', 'hosts', fallback='').split()
        for pat in patterns:
            if any(fnmatch.fnmatch(n, pat) for n in names):
                return site
    return None


class Config(object):

    def __init__(self, site=None):
        self.files = [os.path.join(SITES_DIR, 'default.ini')]
        how = 'option --site'
        if not site:
            site = os.environ.get('ETABLI_SITE')
            how = 'ETABLI_SITE'
        if not site:
            site = detect_site()
            how = 'host name'
        if site:
            path = site_files().get(site)
            if not path:
                die('unknown site %r (known: %s)' % (site, ', '.join(sorted(site_files())) or 'none'))
            self.files.append(path)
        else:
            how = 'no site matched; defaults only'
        for extra in os.environ.get('ETABLI_CONFIG', '').split(':'):
            if extra:
                if not os.path.isfile(extra):
                    die('ETABLI_CONFIG file not found: %s' % extra)
                self.files.append(extra)
        self.site = site or 'default'
        self.site_how = how
        self.p = _parser()
        for f in self.files:
            try:
                with open_text(f) as fh:
                    self.p.read_file(fh, f)
            except configparser.Error as e:
                die('error in %s: %s' % (f, e))

    def get(self, section, key, default=None):
        try:
            return self.p.get(section, key).strip()
        except (configparser.NoSectionError, configparser.NoOptionError):
            return default
        except configparser.InterpolationMissingOptionError as e:
            if e.reference.startswith('env:'):
                die('configuration [%s] %s: environment variable %s is not set (raw value: %s)'
                    % (section, key, e.reference[4:].upper(), self.p.get(section, key, raw=True)))
            die('configuration [%s] %s: %s' % (section, key, e))
        except configparser.Error as e:
            die('configuration [%s] %s: %s' % (section, key, e))

    def getlist(self, section, key):
        v = self.get(section, key, '')
        return v.split() if v else []

    def getint(self, section, key, default):
        v = self.get(section, key, '')
        if not v:
            return default
        try:
            return int(v)
        except ValueError:
            die('configuration [%s] %s: not an integer: %r' % (section, key, v))

    def root(self):
        r = self.get('paths', 'root', '')
        if not r:
            die('[paths] root is not set for site %r (files: %s)' % (self.site, ', '.join(self.files)))
        if not os.path.isabs(r):
            die('[paths] root must be an absolute path: %r' % r)
        return os.path.normpath(r)

    def tmp(self):
        t = self.get('paths', 'tmp', '')
        if not t:
            die('[paths] tmp is not set for site %r' % self.site)
        return os.path.normpath(t)

    def dump(self):
        out = ['# site: %s (%s)' % (self.site, self.site_how)]
        out += ['# file: %s' % f for f in self.files]
        for s in self.p.sections():
            if s == 'env':
                continue
            out.append('[%s]' % s)
            for k in self.p.options(s):
                if k in self.p.defaults():
                    continue
                out.append('%s = %s' % (k, self.get(s, k, '')))
        return '\n'.join(out)
