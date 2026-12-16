cmake_minimum_required(VERSION 3.24)
project(DirectWorker LANGUAGES C CXX)
find_package(Git REQUIRED)
execute_process(COMMAND "${GIT_EXECUTABLE}" describe --tags --exact-match --dirty
    WORKING_DIRECTORY "${LLAMA_SOURCE}" OUTPUT_VARIABLE revision OUTPUT_STRIP_TRAILING_WHITESPACE)
if(NOT revision STREQUAL "b6000")
    message(FATAL_ERROR "Supply reviewed clean llama.cpp b6000 checkout")
endif()
foreach(flag BUILD_SHARED_LIBS LLAMA_BUILD_COMMON LLAMA_BUILD_EXAMPLES LLAMA_BUILD_SERVER
    LLAMA_BUILD_TESTS LLAMA_BUILD_TOOLS LLAMA_CURL GGML_NATIVE GGML_OPENMP GGML_BACKEND_DL
    GGML_CUDA GGML_VULKAN GGML_RPC GGML_AVX512)
    set(${flag} OFF CACHE BOOL "" FORCE)
endforeach()
add_subdirectory("${LLAMA_SOURCE}" llama-build EXCLUDE_FROM_ALL)
add_executable(DirectWorker main.cpp)
target_compile_features(DirectWorker PRIVATE cxx_std_17)
target_link_libraries(DirectWorker PRIVATE llama)
