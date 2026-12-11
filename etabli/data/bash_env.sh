# Sourced by every bash started by `etabli exec` and `etabli shell` (BASH_ENV):
# the module command of the label, with the modules of the label.

if [ -n "$ETABLI_NATIVE" ] && [ -z "$ETABLI_MODULES_OWN" ]
then
  # On the host, with its module command (Lmod, Environment Modules >= 4): keep it and its modules
  if ! declare -F module > /dev/null && [ -f "$ETABLI_MODULES_INIT" ]
  then
    source "$ETABLI_MODULES_INIT"
  fi
else
  # In the image, or on a host whose module command etabli does not use (none, or Environment Modules 3.2):
  # the module command of the label replaces the host's
  unset -f module ml 2> /dev/null
  unset LOADEDMODULES _LMFILES_ MODULEPATH MODULESHOME
  if [ -f "$ETABLI_MODULES_INIT" ]
  then
    source "$ETABLI_MODULES_INIT"
  fi
fi

if declare -F module > /dev/null && [ -n "$ETABLI_MODULEPATH" ] && [ -d "$ETABLI_MODULEPATH" ]
then
  module use "$ETABLI_MODULEPATH"
fi

# only the first bash: its children inherit the module environment
unset BASH_ENV

# home = label: the label's ~/.bashrc, for etabli exec too (etabli shell reads it after its own settings)
if [ -n "$ETABLI_HOME_LABEL" ] && [[ $- != *i* ]] && [ -f "$HOME/.bashrc" ]
then
  source "$HOME/.bashrc"
fi
