cmake_minimum_required(VERSION 3.15...4.4)

project(mrf_native LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT SKBUILD)
  message(WARNING "Build mrf-native with `uv sync` (scikit-build-core), not with CMake directly.")
endif()

find_package(Python 3.13 REQUIRED COMPONENTS Interpreter Development.Module)
find_package(nanobind CONFIG REQUIRED)

# Windows: link the Visual C++ runtime (vcruntime, msvcp) into the module, so that it loads on a
# PC without that runtime installed, and never runs with an older msvcp140.dll that another
# package loaded first (#1775). The variable must be set before nanobind_add_module: it also
# applies to nanobind's static library, and both must use the same runtime.
if(MSVC)
  set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded")
endif()

# The numeric code is a library of its own, without Python: nanobind_add_module compiles the
# sources given to it for size (-Os, /Os), which made the distance query about 2.5 times slower
# with GCC 13. This library keeps CMake's Release options.
find_package(Threads REQUIRED)
add_library(mrf_native_bvh STATIC
  src/basins.cpp src/column_pieces.cpp src/conduction_step.cpp src/fill_order.cpp
  src/filling_flow.cpp src/pressure_system.cpp src/spheres.cpp src/triangle_bvh.cpp)
set_target_properties(mrf_native_bvh PROPERTIES
  POSITION_INDEPENDENT_CODE ON
  CXX_VISIBILITY_PRESET hidden
  VISIBILITY_INLINES_HIDDEN ON)
target_link_libraries(mrf_native_bvh PUBLIC Threads::Threads)
# No fused multiply-add: see "Rounding" in triangle_bvh.cpp, which has the pragma for MSVC.
if(NOT MSVC)
  target_compile_options(mrf_native_bvh PRIVATE -ffp-contract=off)
  # Without these, GCC does not vectorize the loops with a square root or a condition. They let it
  # ignore errno and the floating-point exception flags, which nothing here reads. Unlike the other
  # parts of -ffast-math they change no result.
  set_source_files_properties(src/conduction_step.cpp PROPERTIES
    COMPILE_OPTIONS "-fno-math-errno;-fno-trapping-math")
endif()

nanobind_add_module(_native NB_STATIC src/native.cpp)
target_link_libraries(_native PRIVATE mrf_native_bvh)

# The Universal CRT stays a DLL: it is part of Windows 10 and later. The module then shares the
# C heap, errno and the locale with Python, which a static copy would keep separate.
if(MSVC)
  target_link_options(_native PRIVATE /NODEFAULTLIB:libucrt.lib /DEFAULTLIB:ucrt.lib)
endif()

# Compiler warnings of our own C++ files, as errors. Off by default, so a new compiler never breaks
# a local `uv sync`; CI turns it on. This block stays below all targets: it covers every target
# defined above except nanobind's library, whose headers count as system headers (no warnings).
option(MRF_NATIVE_WARNINGS "Compile the sources of mrf-native with warnings as errors" OFF)
if(MRF_NATIVE_WARNINGS)
  set_target_properties(nanobind-static PROPERTIES SYSTEM ON)
  get_property(own_targets DIRECTORY PROPERTY BUILDSYSTEM_TARGETS)
  list(REMOVE_ITEM own_targets nanobind-static)
  foreach(target IN LISTS own_targets)
    if(MSVC)
      target_compile_options(${target} PRIVATE /W4)
    else()
      target_compile_options(${target} PRIVATE -Wall -Wextra)
    endif()
    set_target_properties(${target} PROPERTIES COMPILE_WARNING_AS_ERROR ON)
  endforeach()
endif()

install(TARGETS _native LIBRARY DESTINATION mrfoundry/native)
