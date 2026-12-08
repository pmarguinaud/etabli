#!/bin/bash
# One build step, inside the image: run-step.sh BUILD_DIR STEP
# Written for etabli; the output goes to BUILD_DIR/.etabli/log.

source "$1/.etabli/env.sh"

if [ "$etabli_env_ok" != 1 ]
then
  echo "etabli: cannot load the modules of the build environment ($1/.etabli/env.sh)" >&2
  exit 1
fi

source "$ETABLI_CODE/recipes/common.sh"
source "$ETABLI_RECIPE"

etabli_run_step "$2"
