#!/bin/sh
# Copyright (c) 2026 Hannes Janetzek
# Licensed under GPLv3 or later - see COPYING
#
# Start ease-mpe: run.sh [options], see run.sh --help
here="$(cd "$(dirname "$0")" && pwd)"
cd "$here" && exec python3 -m ease_mpe "$@"
