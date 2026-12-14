#ifndef _SCRATCHAI_SCRATCHAI_H
#define _SCRATCHAI_SCRATCHAI_H

#include "ExternalAI/Interface/AISEvents.h"
#include "Game.h"
#include "Log.h"
#include "OOAICallback.h"
#include "SkirmishAI.h"

#include <memory>
#include <string>

namespace scratchai {

/**
 * Minimal native C++ Skirmish AI entry point using Recoil's OOAICallback wrapper.
 *
 * NOTE on OOAICallback ownership:
 * Methods returning wrapper objects (e.g. callback->GetEconomy(), callback->GetMap(),
 * callback->GetFriendlyUnits(), unit->GetDef()) allocate wrapper instances on the heap.
 * Wrap single pointers in std::unique_ptr and delete elements of returned vectors.
 */
class CScratchAI {
public:
	explicit CScratchAI(springai::OOAICallback* callback);
	~CScratchAI();

	int HandleEvent(int topic, const void* data);

protected:
	void Log(const std::string& message) const;

	void OnInit(const SInitEvent& event);
	void OnRelease(const SReleaseEvent& event);
	void OnUpdate(const SUpdateEvent& event);
	void OnUnitCreated(const SUnitCreatedEvent& event);
	void OnUnitFinished(const SUnitFinishedEvent& event);
	void OnUnitIdle(const SUnitIdleEvent& event);
	void OnUnitDamaged(const SUnitDamagedEvent& event);
	void OnUnitDestroyed(const SUnitDestroyedEvent& event);
	void OnEnemyEnterLOS(const SEnemyEnterLOSEvent& event);
	void OnEnemyLeaveLOS(const SEnemyLeaveLOSEvent& event);
	void OnEnemyDestroyed(const SEnemyDestroyedEvent& event);
	void OnMessage(const SMessageEvent& event);
	void OnLuaMessage(const SLuaMessageEvent& event);

private:
	// Non-owning pointer; AIExport.cpp deletes callback after deleting CScratchAI.
	springai::OOAICallback* callback;
	int skirmishAIId;
	int teamId;
	int allyTeamId;
	std::unique_ptr<springai::Log> log;
	std::unique_ptr<springai::Game> game;
	std::unique_ptr<springai::SkirmishAI> skirmishAI;
	std::string profileName;
};

} // namespace scratchai

#endif // _SCRATCHAI_SCRATCHAI_H
