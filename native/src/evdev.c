/* The evdev side (evdev.h).
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#define _GNU_SOURCE
#include "evdev.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

/* glibc declares ioctl(int, unsigned long, ...), musl (Alpine, Nura) ioctl(int, int, ...): the
 * request constants above 0x7fffffff then warn (-Woverflow) at every call. One conversion here. */
static int xioctl(int fd, unsigned long request, void *arg)
{
    return ioctl(fd, request, arg);
}

#define BITS_PER_LONG (sizeof(unsigned long) * 8)
#define NLONGS(n) (((n) + BITS_PER_LONG - 1) / BITS_PER_LONG)
#define TEST_BIT(bits, n) (((bits)[(n) / BITS_PER_LONG] >> ((n) % BITS_PER_LONG)) & 1UL)

/* ---- The protocol B parser --------------------------------------------------------------- */

void mt_init(mt_parser *p, int32_t nslots, int fd, mt_touch_fn fn, void *user)
{
    memset(p, 0, sizeof *p);
    p->nslots = nslots < 1 ? 1 : nslots > MT_MAX_SLOTS ? MT_MAX_SLOTS : nslots;
    p->fd = fd;
    p->fn = fn;
    p->user = user;
    for (int i = 0; i < MT_MAX_SLOTS; i++) {
        mt_slot *s = &p->slots[i];
        s->tid = s->reported = -1;
        s->x = s->y = 0;
        s->pressure = s->major = s->minor = -1;
        s->wmajor = s->wminor = -1;
        s->orientation = MT_UNKNOWN;
    }
}

static void frame(mt_parser *p, uint64_t time_us)
{
    for (int i = 0; i < p->nslots; i++) {
        mt_slot *s = &p->slots[i];
        if (s->reported != -1 && s->tid != s->reported) {
            int32_t id = s->reported;
            s->reported = -1;
            p->fn(p->user, EASEMPE_UP, id, s, time_us);
        }
    }
    for (int i = 0; i < p->nslots; i++) {
        mt_slot *s = &p->slots[i];
        if (s->tid == -1) {
            s->dirty = 0;
            continue;
        }
        if (s->reported == -1) {
            s->reported = s->tid;
            p->fn(p->user, EASEMPE_DOWN, s->tid, s, time_us);
        } else if (s->dirty) {
            p->fn(p->user, EASEMPE_MOVE, s->tid, s, time_us);
        }
        s->dirty = 0;
    }
}

void mt_feed(mt_parser *p, const easempe_input_event *ev)
{
    if (ev->type == EV_SYN) {
        if (ev->code == SYN_DROPPED) {
            p->dropped = 1;
            p->syn_dropped++;
        } else if (ev->code == SYN_REPORT) {
            if (p->dropped) {
                p->dropped = 0;
                if (p->fd >= 0)
                    mt_resync(p);
            }
            frame(p, (uint64_t)ev->sec * 1000000u + (uint64_t)ev->usec);
        }
        return;
    }
    if (p->dropped || ev->type != EV_ABS)
        return;
    if (ev->code == ABS_MT_SLOT) {
        p->cur = ev->value;
        return;
    }
    if (p->cur < 0 || p->cur >= p->nslots)
        return;
    mt_slot *s = &p->slots[p->cur];
    switch (ev->code) {
    case ABS_MT_TRACKING_ID: s->tid = ev->value < 0 ? -1 : ev->value; break;
    case ABS_MT_POSITION_X: s->x = ev->value; break;
    case ABS_MT_POSITION_Y: s->y = ev->value; break;
    case ABS_MT_PRESSURE: s->pressure = ev->value; break;
    case ABS_MT_TOUCH_MAJOR: s->major = ev->value; break;
    case ABS_MT_TOUCH_MINOR: s->minor = ev->value; break;
    case ABS_MT_WIDTH_MAJOR: s->wmajor = ev->value; break;
    case ABS_MT_WIDTH_MINOR: s->wminor = ev->value; break;
    case ABS_MT_ORIENTATION: s->orientation = ev->value; break;
    default: return;
    }
    s->dirty = 1;
}

int mt_resync(mt_parser *p)
{
    static const unsigned codes[] = {ABS_MT_TRACKING_ID, ABS_MT_POSITION_X, ABS_MT_POSITION_Y,
                                     ABS_MT_PRESSURE, ABS_MT_TOUCH_MAJOR, ABS_MT_TOUCH_MINOR,
                                     ABS_MT_WIDTH_MAJOR, ABS_MT_WIDTH_MINOR, ABS_MT_ORIENTATION};
    struct { uint32_t code; int32_t values[MT_MAX_SLOTS]; } req;
    for (size_t c = 0; c < sizeof codes / sizeof codes[0]; c++) {
        if ((codes[c] == ABS_MT_PRESSURE && !p->has_pressure) || (codes[c] == ABS_MT_TOUCH_MAJOR && !p->has_major) ||
            (codes[c] == ABS_MT_TOUCH_MINOR && !p->has_minor) || (codes[c] == ABS_MT_WIDTH_MAJOR && !p->has_wmajor) ||
            (codes[c] == ABS_MT_WIDTH_MINOR && !p->has_wminor) || (codes[c] == ABS_MT_ORIENTATION && !p->has_orientation))
            continue;
        memset(&req, 0, sizeof req);
        req.code = codes[c];
        if (xioctl(p->fd, EVIOCGMTSLOTS(sizeof req), &req) < 0) {
            if (codes[c] == ABS_MT_TRACKING_ID)
                return -errno;
            continue;  /* an axis the device lacks */
        }
        for (int i = 0; i < p->nslots; i++) {
            mt_slot *s = &p->slots[i];
            int32_t v = req.values[i];
            switch (codes[c]) {
            case ABS_MT_TRACKING_ID: s->tid = v < 0 ? -1 : v; break;
            case ABS_MT_POSITION_X: s->x = v; break;
            case ABS_MT_POSITION_Y: s->y = v; break;
            case ABS_MT_PRESSURE: s->pressure = v; break;
            case ABS_MT_TOUCH_MAJOR: s->major = v; break;
            case ABS_MT_TOUCH_MINOR: s->minor = v; break;
            case ABS_MT_WIDTH_MAJOR: s->wmajor = v; break;
            case ABS_MT_WIDTH_MINOR: s->wminor = v; break;
            case ABS_MT_ORIENTATION: s->orientation = v; break;
            }
            s->dirty = 1;
        }
    }
    struct input_absinfo slot;
    if (xioctl(p->fd, EVIOCGABS(ABS_MT_SLOT), &slot) == 0)
        p->cur = slot.value;
    return 0;
}

/* ---- The device ------------------------------------------------------------------------- */

int evdev_caps_match(const unsigned long *props, const unsigned long *abs_bits, const unsigned long *key_bits)
{
    if (!TEST_BIT(props, INPUT_PROP_DIRECT))
        return 0;
    if (!TEST_BIT(abs_bits, ABS_MT_SLOT) || !TEST_BIT(abs_bits, ABS_MT_POSITION_X) ||
        !TEST_BIT(abs_bits, ABS_MT_POSITION_Y))
        return 0;
    if (TEST_BIT(key_bits, BTN_TOOL_PEN) || TEST_BIT(key_bits, BTN_STYLUS))
        return 0;
    return 1;
}

static int read_caps(int fd, unsigned long *props, unsigned long *abs_bits, unsigned long *key_bits)
{
    memset(props, 0, NLONGS(INPUT_PROP_CNT) * sizeof(long));
    memset(abs_bits, 0, NLONGS(ABS_CNT) * sizeof(long));
    memset(key_bits, 0, NLONGS(KEY_CNT) * sizeof(long));
    if (xioctl(fd, EVIOCGPROP(NLONGS(INPUT_PROP_CNT) * sizeof(long)), props) < 0)
        return -errno;
    if (xioctl(fd, EVIOCGBIT(EV_ABS, NLONGS(ABS_CNT) * sizeof(long)), abs_bits) < 0)
        return -errno;
    xioctl(fd, EVIOCGBIT(EV_KEY, NLONGS(KEY_CNT) * sizeof(long)), key_bits);
    return 0;
}

/* The entry of an open device: 0, or -ENOTSUP if it has no multitouch positions. */
static int describe(int fd, const char *path, easempe_device_entry *entry)
{
    unsigned long props[NLONGS(INPUT_PROP_CNT)], abs_bits[NLONGS(ABS_CNT)], key_bits[NLONGS(KEY_CNT)];
    int err = read_caps(fd, props, abs_bits, key_bits);
    if (err != 0)
        return err;
    if (!TEST_BIT(abs_bits, ABS_MT_POSITION_X) || !TEST_BIT(abs_bits, ABS_MT_POSITION_Y))
        return -ENOTSUP;
    memset(entry, 0, sizeof *entry);
    easempe_device_info *info = &entry->info;
    snprintf(info->path, sizeof info->path, "%s", path);
    if (xioctl(fd, EVIOCGNAME(sizeof info->name - 1), info->name) < 0)
        info->name[0] = 0;
    struct input_absinfo a;
    if (xioctl(fd, EVIOCGABS(ABS_MT_POSITION_X), &a) == 0) {
        info->x_min = a.minimum;
        info->x_max = a.maximum;
        info->x_resolution = a.resolution;
    }
    if (xioctl(fd, EVIOCGABS(ABS_MT_POSITION_Y), &a) == 0) {
        info->y_min = a.minimum;
        info->y_max = a.maximum;
        info->y_resolution = a.resolution;
    }
    if (TEST_BIT(abs_bits, ABS_MT_SLOT) && xioctl(fd, EVIOCGABS(ABS_MT_SLOT), &a) == 0)
        info->slots = a.maximum + 1;
    if (TEST_BIT(abs_bits, ABS_MT_PRESSURE) && xioctl(fd, EVIOCGABS(ABS_MT_PRESSURE), &a) == 0) {
        info->has_pressure = 1;
        info->pressure_min = a.minimum;
        info->pressure_max = a.maximum;
    }
    if (TEST_BIT(abs_bits, ABS_MT_TOUCH_MAJOR) && xioctl(fd, EVIOCGABS(ABS_MT_TOUCH_MAJOR), &a) == 0) {
        info->has_major = 1;
        info->major_max = a.maximum;
    }
    if (TEST_BIT(abs_bits, ABS_MT_TOUCH_MINOR) && xioctl(fd, EVIOCGABS(ABS_MT_TOUCH_MINOR), &a) == 0) {
        info->has_minor = 1;
        info->minor_max = a.maximum;
    }
    info->has_width_major = (int32_t)TEST_BIT(abs_bits, ABS_MT_WIDTH_MAJOR);
    info->has_width_minor = (int32_t)TEST_BIT(abs_bits, ABS_MT_WIDTH_MINOR);
    if (TEST_BIT(abs_bits, ABS_MT_ORIENTATION) && xioctl(fd, EVIOCGABS(ABS_MT_ORIENTATION), &a) == 0) {
        info->has_orientation = 1;
        info->orientation_min = a.minimum;
        info->orientation_max = a.maximum;
    }
    entry->direct = (int32_t)TEST_BIT(props, INPUT_PROP_DIRECT);
    entry->pen = TEST_BIT(key_bits, BTN_TOOL_PEN) || TEST_BIT(key_bits, BTN_STYLUS);
    entry->protocol_b = (int32_t)TEST_BIT(abs_bits, ABS_MT_SLOT);
    entry->usable = evdev_caps_match(props, abs_bits, key_bits);
    return 0;
}

int evdev_open(const char *path, easempe_device_info *info)
{
    int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0)
        return -errno;
    easempe_device_entry entry;
    int err = describe(fd, path, &entry);
    if (err == 0 && !entry.protocol_b)
        err = -ENOTSUP;  /* not a protocol B multitouch device */
    int clock = CLOCK_MONOTONIC;
    if (err == 0 && xioctl(fd, EVIOCSCLOCKID, &clock) < 0)
        err = -errno;
    if (err != 0) {
        close(fd);
        return err;
    }
    *info = entry.info;
    return fd;
}

static int event_number(const char *name)
{
    if (strncmp(name, "event", 5) != 0)
        return -1;
    char *end;
    long n = strtol(name + 5, &end, 10);
    return *end == 0 && end != name + 5 && n >= 0 && n < 100000 ? (int)n : -1;
}

static int cmp_int(const void *a, const void *b)
{
    return *(const int *)a - *(const int *)b;
}

int evdev_list(const char *dir, easempe_device_entry *entries, size_t max, int usable_only)
{
    DIR *d = opendir(dir);
    if (d == NULL)
        return -errno;
    int numbers[1024];
    size_t n = 0;
    struct dirent *de;
    while ((de = readdir(d)) != NULL && n < sizeof numbers / sizeof numbers[0]) {
        int num = event_number(de->d_name);
        if (num >= 0)
            numbers[n++] = num;
    }
    closedir(d);
    qsort(numbers, n, sizeof numbers[0], cmp_int);
    int count = 0;
    for (size_t i = 0; i < n; i++) {
        char path[300];
        snprintf(path, sizeof path, "%s/event%d", dir, numbers[i]);
        int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        if (fd < 0)
            continue;
        easempe_device_entry entry;
        int err = describe(fd, path, &entry);
        close(fd);
        if (err != 0 || (usable_only && !entry.usable))
            continue;
        if ((size_t)count < max)
            entries[count] = entry;
        count++;
    }
    return count;
}

int easempe_list_devices(easempe_device_entry *entries, size_t max)
{
    return evdev_list("/dev/input", entries, max, 0);
}

int easempe_find_device(char *path, size_t size)
{
    easempe_device_entry first;
    int n = evdev_list("/dev/input", &first, 1, 1);
    if (n < 0)
        return n;
    if (n == 0)
        return -ENODEV;
    if ((size_t)snprintf(path, size, "%s", first.info.path) >= size)
        return -ENAMETOOLONG;
    return 0;
}
