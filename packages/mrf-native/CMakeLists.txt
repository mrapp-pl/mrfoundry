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

nanobind_add_module(_native NB_STATIC src/native.cpp)

install(TARGETS _native LIBRARY DESTINATION mrfoundry/native)
