/* The coordinate transform: device -> screen -> grid (easempe.h, easempe_transform).
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <errno.h>
#include <string.h>

#include "easempe.h"

void easempe_transform_init(easempe_transform *t)
{
    memset(t, 0, sizeof *t);
    t->size = sizeof *t;
    t->matrix[0] = 1;
    t->matrix[4] = 1;
    t->screen_width = 1;
    t->screen_height = 1;
}

int easempe_map_point(const easempe_transform *t, const easempe_device_info *info, double raw_x, double raw_y,
                      double *x, double *y)
{
    double xr = (double)info->x_max - info->x_min, yr = (double)info->y_max - info->y_min;
    if (t->size != sizeof *t || !(xr > 0) || !(yr > 0))
        return -EINVAL;
    double u = (raw_x - info->x_min) / xr;
    double v = (raw_y - info->y_min) / yr;
    if (t->use_matrix) {
        const double *m = t->matrix;
        double u2 = m[0] * u + m[1] * v + m[2];
        double v2 = m[3] * u + m[4] * v + m[5];
        u = u2;
        v = v2;
    }
    double sx, sy;
    switch (t->rotation) {
    case 90: sx = 1 - v; sy = u; break;
    case 180: sx = 1 - u; sy = 1 - v; break;
    case 270: sx = v; sy = 1 - u; break;
    case 0: sx = u; sy = v; break;
    default: return -EINVAL;
    }
    if (t->flip_x)
        sx = 1 - sx;
    if (t->flip_y)
        sy = 1 - sy;
    if (t->grid_width > 0 && t->grid_height > 0) {
        double px = sx * t->screen_width, py = sy * t->screen_height;
        sx = (px - t->grid_x) / t->grid_width;
        sy = (py - t->grid_y) / t->grid_height;
    }
    *x = sx;
    *y = sy;
    return 0;
}
