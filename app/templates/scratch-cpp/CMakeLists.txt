### Minimal native Skirmish AI config using Recoil's C++ OOAICallback wrapper

set(CMAKE_CXX_STANDARD 20)

set(mySourceDirRel         "src")
set(additionalSources      "")
set(additionalCompileFlags "-Wall")
set(additionalLibraries    ${Cpp_AIWRAPPER_TARGET} CUtils)

if (BUILD_Cpp_AIWRAPPER)
	include_directories(BEFORE ${Cpp_AIWRAPPER_INCLUDE_DIRS})
	configure_native_skirmish_ai(mySourceDirRel additionalSources additionalCompileFlags additionalLibraries)
else (BUILD_Cpp_AIWRAPPER)
	message("warning: Native Skirmish AI will not be built! (missing Cpp Wrapper)")
endif (BUILD_Cpp_AIWRAPPER)
