# libeasempe: the native realtime path of ease-mpe (doc/NATIVE.md)
# Copyright (c) 2026 Hannes Janetzek
# SPDX-License-Identifier: GPL-3.0-or-later

project('easempe', 'c',
  version: '0.9.0',
  license: 'GPL-3.0-or-later',
  meson_version: '>= 0.60',
  default_options: ['c_std=gnu11', 'warning_level=3', 'buildtype=debugoptimized'])

cc = meson.get_compiler('c')
threads = dependency('threads')
libm = cc.find_library('m', required: false)
jack = dependency('jack', required: get_option('jack'))

# -ffp-contract=off: no fused multiply-add (aarch64 contracts a * b + c by default), so the
# model's floating point matches Python's bit for bit (the parity tests)
cargs = ['-DEASEMPE_VERSION_STRING="@0@"'.format(meson.project_version()), '-ffp-contract=off']
if jack.found()
  cargs += '-DEASEMPE_HAVE_JACK=1'
endif

inc = include_directories('include', 'src')
sources = files('src/engine.c', 'src/evdev.c', 'src/jack_out.c', 'src/model.c', 'src/remote_grid.c',
  'src/transform.c')
deps = [threads, libm, jack]

lib = library('easempe', sources,
  include_directories: inc,
  c_args: cargs,
  dependencies: deps,
  gnu_symbol_visibility: 'hidden',
  version: '2.3.0',
  soversion: '2',
  install: true)

install_headers('include/easempe.h', 'include/easempe_surface.h')

pkg = import('pkgconfig')
pkg.generate(lib,
  name: 'easempe',
  description: 'ease-mpe native realtime path: evdev touches to MPE over JACK MIDI',
  filebase: 'easempe')

if get_option('install_data')
  install_data('../data/ease-mpe.desktop', install_dir: get_option('datadir') / 'applications')
  install_data('../data/ease-mpe.svg', install_dir: get_option('datadir') / 'icons' / 'hicolor' / 'scalable' / 'apps')
endif

if get_option('tests')
  # The unit tests link the sources directly (the internal functions are hidden in the library)
  unit = executable('test_unit', ['tests/test_unit.c', sources],
    include_directories: inc, c_args: cargs, dependencies: deps)
  test('unit', unit)
  # the remote surfaces' shared memory (header only)
  surface = executable('test_surface', 'tests/test_surface.c',
    include_directories: inc, dependencies: threads)
  test('surface', surface)
  # the engine's remote grid (the public API, the latency printed)
  grid = executable('test_grid', 'tests/test_grid.c',
    include_directories: inc, link_with: lib, dependencies: threads)
  test('grid', grid, timeout: 60)
  # both public headers in one C++ unit (when a C++ compiler is there)
  if add_languages('cpp', required: false, native: false)
    headers = executable('test_headers', 'tests/test_headers.cpp', include_directories: inc)
    test('headers', headers)
  endif
  if jack.found()
    jtest = executable('test_jack', 'tests/test_jack.c',
      include_directories: inc, link_with: lib, dependencies: [threads, jack])
    test('jack', jtest, timeout: 60)
  endif
endif
