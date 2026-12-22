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

nanobind_add_module(_native NB_STATIC src/native.cpp)

# The Universal CRT stays a DLL: it is part of Windows 10 and later. The module then shares the
# C heap, errno and the locale with Python, which a static copy would keep separate.
if(MSVC)
  target_link_options(_native PRIVATE /NODEFAULTLIB:libucrt.lib /DEFAULTLIB:ucrt.lib)
endif()

install(TARGETS _native LIBRARY DESTINATION mrfoundry/native)
