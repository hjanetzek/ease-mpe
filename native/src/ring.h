/* A lock-free single-producer single-consumer ring of fixed-size items.
 *
 * The producer owns `head`, the consumer `tail`; each reads the other's with acquire and
 * publishes its own with release. Capacity is a power of two; one ring holds capacity items
 * (the indices run freely and are masked).
 *
 * Copyright (c) 2026 Hannes Janetzek
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef EASEMPE_RING_H
#define EASEMPE_RING_H

#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct spsc_ring {
    _Alignas(64) _Atomic uint32_t head;  /* written by the producer */
    _Alignas(64) _Atomic uint32_t tail;  /* written by the consumer */
    _Alignas(64) uint32_t mask;
    uint32_t item_size;
    unsigned char *items;
} spsc_ring;

/* capacity: a power of two. 0 or -1 (no memory / bad capacity). */
static inline int spsc_init(spsc_ring *r, uint32_t capacity, uint32_t item_size)
{
    if (capacity == 0 || (capacity & (capacity - 1)) != 0)
        return -1;
    r->items = calloc(capacity, item_size);
    if (r->items == NULL)
        return -1;
    atomic_init(&r->head, 0);
    atomic_init(&r->tail, 0);
    r->mask = capacity - 1;
    r->item_size = item_size;
    return 0;
}

static inline void spsc_free(spsc_ring *r)
{
    free(r->items);
    r->items = NULL;
}

/* Producer: 1 if pushed, 0 if full. */
static inline int spsc_push(spsc_ring *r, const void *item)
{
    uint32_t head = atomic_load_explicit(&r->head, memory_order_relaxed);
    uint32_t tail = atomic_load_explicit(&r->tail, memory_order_acquire);
    if (head - tail > r->mask)
        return 0;
    memcpy(r->items + (size_t)(head & r->mask) * r->item_size, item, r->item_size);
    atomic_store_explicit(&r->head, head + 1, memory_order_release);
    return 1;
}

/* Consumer: the oldest item without taking it, NULL if empty. */
static inline const void *spsc_peek(spsc_ring *r)
{
    uint32_t tail = atomic_load_explicit(&r->tail, memory_order_relaxed);
    uint32_t head = atomic_load_explicit(&r->head, memory_order_acquire);
    if (head == tail)
        return NULL;
    return r->items + (size_t)(tail & r->mask) * r->item_size;
}

/* Consumer: drop the item spsc_peek gave. */
static inline void spsc_drop(spsc_ring *r)
{
    uint32_t tail = atomic_load_explicit(&r->tail, memory_order_relaxed);
    atomic_store_explicit(&r->tail, tail + 1, memory_order_release);
}

/* Consumer: 1 and the item, 0 if empty. */
static inline int spsc_pop(spsc_ring *r, void *item)
{
    const void *p = spsc_peek(r);
    if (p == NULL)
        return 0;
    memcpy(item, p, r->item_size);
    spsc_drop(r);
    return 1;
}

/* Either side: the items waiting (a snapshot). */
static inline uint32_t spsc_count(spsc_ring *r)
{
    return atomic_load_explicit(&r->head, memory_order_acquire) - atomic_load_explicit(&r->tail, memory_order_acquire);
}

#endif
