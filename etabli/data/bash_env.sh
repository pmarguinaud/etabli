# Sourced by every bash started by `etabli exec` and `etabli shell` (BASH_ENV), inside the image:
# the image's module command, with the modules of the label.

# The host's module command and variables (e.g. Environment Modules 3.2 on Belenos) mean nothing here
unset -f module ml 2> /dev/null
unset LOADEDMODULES _LMFILES_ MODULEPATH MODULESHOME

if [ -f /usr/share/modules/init/bash ]
then
  source /usr/share/modules/init/bash
  if [ -n "$ETABLI_MODULEPATH" ] && [ -d "$ETABLI_MODULEPATH" ]
  then
    module use "$ETABLI_MODULEPATH"
  fi
fi

# only the first bash: its children inherit the module environment
unset BASH_ENV
