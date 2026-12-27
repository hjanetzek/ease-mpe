// Copyright (c) 2026 Hannes Janetzek
// Licensed under GPLv3 or later - see COPYING

// Both public headers in one C++ unit (the enum easempe_surface_kind and the type easempe_surface
// once clashed).
#include "easempe.h"
#include "easempe_surface.h"

int main()
{
    easempe_surface_kind kind = EASEMPE_SURFACE_PADS;
    return (sizeof(easempe_surface) == 280192 && kind == 1) ? 0 : 1;
}
