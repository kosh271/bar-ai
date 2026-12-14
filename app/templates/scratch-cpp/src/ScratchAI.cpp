#include "ScratchAI.h"

#include "Info.h"
#include "OptionValues.h"

namespace scratchai {

CScratchAI::CScratchAI(springai::OOAICallback* callback)
	: callback(callback)
	, skirmishAIId(callback != nullptr ? callback->GetSkirmishAIId() : -1)
	, teamId(-1)
	, allyTeamId(-1)
	, log(callback != nullptr ? callback->GetLog() : nullptr)
	, game(callback != nullptr ? callback->GetGame() : nullptr)
	, skirmishAI(callback != nullptr ? callback->GetSkirmishAI() : nullptr)
	, profileName("default")
{
	if (skirmishAI) {
		teamId = skirmishAI->GetTeamId();
	}
	if (game) {
		allyTeamId = game->GetMyAllyTeam();
	}
}

CScratchAI::~CScratchAI() = default;

void CScratchAI::Log(const std::string& message) const {
	if (log) {
		log->DoLog(message.c_str());
	}
}

int CScratchAI::HandleEvent(int topic, const void* data) {
	switch (topic) {
		case EVENT_INIT:
			OnInit(*static_cast<const SInitEvent*>(data));
			break;
		case EVENT_RELEASE:
			OnRelease(*static_cast<const SReleaseEvent*>(data));
			break;
		case EVENT_UPDATE:
			OnUpdate(*static_cast<const SUpdateEvent*>(data));
			break;
		case EVENT_UNIT_CREATED:
			OnUnitCreated(*static_cast<const SUnitCreatedEvent*>(data));
			break;
		case EVENT_UNIT_FINISHED:
			OnUnitFinished(*static_cast<const SUnitFinishedEvent*>(data));
			break;
		case EVENT_UNIT_IDLE:
			OnUnitIdle(*static_cast<const SUnitIdleEvent*>(data));
			break;
		case EVENT_UNIT_DAMAGED:
			OnUnitDamaged(*static_cast<const SUnitDamagedEvent*>(data));
			break;
		case EVENT_UNIT_DESTROYED:
			OnUnitDestroyed(*static_cast<const SUnitDestroyedEvent*>(data));
			break;
		case EVENT_ENEMY_ENTER_LOS:
			OnEnemyEnterLOS(*static_cast<const SEnemyEnterLOSEvent*>(data));
			break;
		case EVENT_ENEMY_LEAVE_LOS:
			OnEnemyLeaveLOS(*static_cast<const SEnemyLeaveLOSEvent*>(data));
			break;
		case EVENT_ENEMY_DESTROYED:
			OnEnemyDestroyed(*static_cast<const SEnemyDestroyedEvent*>(data));
			break;
		case EVENT_MESSAGE:
			OnMessage(*static_cast<const SMessageEvent*>(data));
			break;
		case EVENT_LUA_MESSAGE:
			OnLuaMessage(*static_cast<const SLuaMessageEvent*>(data));
			break;
		default:
			break;
	}
	return 0;
}

void CScratchAI::OnInit(const SInitEvent& event) {
	(void)event;
	std::string aiName = "ScratchAI";
	if (skirmishAI) {
		std::unique_ptr<springai::OptionValues> options(skirmishAI->GetOptionValues());
		if (options) {
			const char* profile = options->GetValueByKey("profile");
			if (profile != nullptr && profile[0] != '\0') {
				profileName = profile;
			}
		}
		std::unique_ptr<springai::Info> info(skirmishAI->GetInfo());
		if (info) {
			const char* name = info->GetValueByKey("name");
			if (name != nullptr && name[0] != '\0') {
				aiName = name;
			}
		}
	}
	Log("Load profile: " + profileName);
	Log(aiName + " (" + std::to_string(teamId) + ") initialized!");
}

void CScratchAI::OnRelease(const SReleaseEvent& event) {
	// event.reason indicates why the AI was released.
	(void)event;
}

void CScratchAI::OnUpdate(const SUpdateEvent& event) {
	// event.frame increments once per simulation frame (30 frames/second).
	(void)event;
}

void CScratchAI::OnUnitCreated(const SUnitCreatedEvent& event) {
	// event.unit, event.builder
	(void)event;
}

void CScratchAI::OnUnitFinished(const SUnitFinishedEvent& event) {
	// event.unit
	(void)event;
}

void CScratchAI::OnUnitIdle(const SUnitIdleEvent& event) {
	// event.unit
	(void)event;
}

void CScratchAI::OnUnitDamaged(const SUnitDamagedEvent& event) {
	// event.unit, event.attacker, event.damage, event.dir_posF3, event.weaponDefId, event.paralyzer
	(void)event;
}

void CScratchAI::OnUnitDestroyed(const SUnitDestroyedEvent& event) {
	// event.unit, event.attacker
	(void)event;
}

void CScratchAI::OnEnemyEnterLOS(const SEnemyEnterLOSEvent& event) {
	// event.enemy
	(void)event;
}

void CScratchAI::OnEnemyLeaveLOS(const SEnemyLeaveLOSEvent& event) {
	// event.enemy
	(void)event;
}

void CScratchAI::OnEnemyDestroyed(const SEnemyDestroyedEvent& event) {
	// event.enemy, event.attacker
	(void)event;
}

void CScratchAI::OnMessage(const SMessageEvent& event) {
	// event.player, event.message
	(void)event;
}

void CScratchAI::OnLuaMessage(const SLuaMessageEvent& event) {
	// event.inData
	(void)event;
}

} // namespace scratchai
