# Sourced by every bash started by `etabli exec` and `etabli shell` (BASH_ENV):
# the module command of the label, with the modules of the label.

if [ -n "$ETABLI_NATIVE" ] && [ -z "$ETABLI_MODULES_OWN" ]
then
  # On the host, with its module command (Lmod, Environment Modules >= 4): keep the command
  if ! declare -F module > /dev/null && [ -f "$ETABLI_MODULES_INIT" ]
  then
    source "$ETABLI_MODULES_INIT"
  fi
  # [run] host_modules = hide (default): none of the host's modules, loaded or available, only the label's
  if declare -F module > /dev/null && [ "$ETABLI_HOST_MODULES" != keep ]
  then
    module --force purge > /dev/null 2>&1 || module purge > /dev/null 2>&1
    # the directories first: the module command must run with the usual IFS (Lmod's does word splitting)
    IFS=: read -r -a etabli_dirs <<< "$MODULEPATH"
    for etabli_dir in "${etabli_dirs[@]}"
    do
      [ -n "$etabli_dir" ] && module unuse "$etabli_dir" > /dev/null 2>&1
    done
    unset etabli_dirs etabli_dir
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
