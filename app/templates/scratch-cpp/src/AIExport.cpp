/* This file is part of the Spring engine (GPL v2 or later), see LICENSE.html */

#include "AIExport.h"

#include "ExternalAI/Interface/AISEvents.h"
#include "OOAICallback.h"
#include "WrappOOAICallback.h"

#include "ScratchAI.h"

#include <map>
#include <stdexcept>
#include <string>

static std::map<int, scratchai::CScratchAI*> myAIs;
static std::map<int, springai::OOAICallback*> myAICallbacks;

static const int ERROR_SHIFT = 100;

#define CATCH_CPP_AI_EXCEPTION(RETURN_VAR) \
	catch (int err) {                      \
		RETURN_VAR = err;                  \
	} catch (const std::exception&) {      \
		RETURN_VAR = ERROR_SHIFT + 2;      \
	} catch (const std::string&) {         \
		RETURN_VAR = ERROR_SHIFT + 3;      \
	} catch (const char*) {                \
		RETURN_VAR = ERROR_SHIFT + 4;      \
	} catch (...) {                        \
		RETURN_VAR = ERROR_SHIFT + 5;      \
	}

EXPORT(int) init(int skirmishAIId, const struct SSkirmishAICallback* innerCallback) {
	int ret = ERROR_SHIFT + 1;
	try {
		springai::OOAICallback* clb = springai::WrappOOAICallback::GetInstance(innerCallback, skirmishAIId);
		scratchai::CScratchAI* ai = new scratchai::CScratchAI(clb);
		myAIs[skirmishAIId] = ai;
		myAICallbacks[skirmishAIId] = clb;
		ret = 0;
	} CATCH_CPP_AI_EXCEPTION(ret);
	return ret;
}

EXPORT(int) release(int skirmishAIId) {
	int ret = ERROR_SHIFT + 1;
	try {
		auto aiIt = myAIs.find(skirmishAIId);
		if (aiIt != myAIs.end()) {
			delete aiIt->second;
			myAIs.erase(aiIt);
		}
		auto clbIt = myAICallbacks.find(skirmishAIId);
		if (clbIt != myAICallbacks.end()) {
			delete clbIt->second;
			myAICallbacks.erase(clbIt);
		}
		ret = 0;
	} CATCH_CPP_AI_EXCEPTION(ret);
	return ret;
}

EXPORT(int) handleEvent(int skirmishAIId, int topic, const void* data) {
	int ret = ERROR_SHIFT + 1;
	try {
		auto aiIt = myAIs.find(skirmishAIId);
		if (aiIt != myAIs.end()) {
			ret = aiIt->second->HandleEvent(topic, data);
		}
	} CATCH_CPP_AI_EXCEPTION(ret);
	return ret;
}
