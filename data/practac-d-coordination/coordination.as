#include "../__shared__/task.as"
#include "../__shared__/unit.as"

namespace Coordination {

const string channel = "pdc1:";
const string activeParam = "pdc_active";
array<Id> combat;
array<Id> detached;
int operation = 0;
int claimedAt = 0;
bool acknowledged = false;

void Finished(CCircuitUnit@ unit)
{
	const CCircuitDef@ def = unit.circuitDef;
	const Type role = def.GetMainRole();
	if (def.IsMobile() && !def.IsAbleToFly() && def.GetSurfThreat() > 0.0f
			&& (role == Unit::Role::ASSAULT.type || role == Unit::Role::SKIRM.type
				|| role == Unit::Role::RIOT.type || role == Unit::Role::RAIDER.type))
		combat.insertLast(unit.id);
}

void Destroyed(CCircuitUnit@ unit)
{
	const int index = combat.find(unit.id);
	if (index >= 0)
		combat.removeAt(index);
}

array<array<Id>> Available()
{
	array<array<Id>> groups;
	array<IUnitTask@> scanned;
	for (uint i = 0; i < combat.length() && groups.length() < 3; ++i) {
		CCircuitUnit@ unit = ai.GetTeamUnit(combat[i]);
		if (unit is null || unit.task is null || unit.task.GetType() != Task::Type::FIGHTER)
			continue;
		IUnitTask@ owner = unit.task;
		IFighterTask@ task = cast<IFighterTask>(owner);
		if (task is null || (task.GetFightType() != Task::FightType::ATTACK
				&& task.GetFightType() != Task::FightType::RAID) || scanned.findByRef(owner) >= 0)
			continue;
		scanned.insertLast(owner);
		array<Id> candidate;
		for (uint j = 0; j < combat.length() && candidate.length() < 5; ++j) {
			CCircuitUnit@ member = ai.GetTeamUnit(combat[j]);
			if (member !is null && member.task is owner)
				candidate.insertLast(combat[j]);
		}
		if (candidate.length() >= 2)
			groups.insertLast(candidate);
	}
	return groups;
}

string Encode(const array<Id>& in units)
{
	string result;
	for (uint i = 0; i < units.length(); ++i)
		result += (i == 0 ? "" : ",") + units[i];
	return result;
}

void Release()
{
	uint returned = 0;
	for (uint i = 0; i < detached.length(); ++i) {
		if (ai.GetTeamUnit(detached[i]) !is null && ai.UnitControl(detached[i], true))
			++returned;
	}
	AiLog("PDC_RELEASE " + ai.teamId + " " + operation + " " + ai.frame + " " + returned);
	detached.resize(0);
	operation = 0;
	acknowledged = false;
}

void Update()
{
	if (operation > 0) {
		const bool active = int(ai.GetTeamRulesParam(activeParam, 0.f)) == operation;
		const bool ended = int(ai.GetTeamRulesParam("pdc_last_plan", 0.f)) == operation;
		acknowledged = acknowledged || active;
		if (!active && (acknowledged || ended || ai.frame - claimedAt >= 120))
			Release();
		return;
	}
	if (ai.GetGameRulesParam("pdc_api", 0.f) != 1.f)
		return;
	const array<array<Id>> groups = Available();
	string roster;
	uint largest = 0;
	for (uint i = 0; i < groups.length(); ++i) {
		if (groups[i].length() > largest)
			largest = groups[i].length();
		roster += (i == 0 ? "" : "/") + Encode(groups[i]);
	}
	if (ai.frame % 1800 < 30) {
		AiLog("PDC_POOL " + ai.teamId + " " + ai.frame + " " + combat.length() + " " + largest);
		uint inAttack = 0, inRaid = 0, other = 0;
		for (uint i = 0; i < combat.length(); ++i) {
			CCircuitUnit@ unit = ai.GetTeamUnit(combat[i]);
			IFighterTask@ task;
			if (unit !is null && unit.task !is null && unit.task.GetType() == Task::Type::FIGHTER)
				@task = cast<IFighterTask>(unit.task);
			if (task !is null && task.GetFightType() == Task::FightType::ATTACK)
				++inAttack;
			else if (task !is null && task.GetFightType() == Task::FightType::RAID)
				++inRaid;
			else
				++other;
		}
		AiLog("PDC_TASKS " + ai.teamId + " " + ai.frame + " " + inAttack + " " + inRaid
			+ " " + other + " " + groups.length());
	}
	const string reply = ai.CallUI(channel + "poll:" + roster);
	const array<string>@ parts = reply.split(":");
	if (parts.length() != 3 || groups.isEmpty())
		return;
	const string phase = parts[0];
	const int plan = int(parseInt(parts[1]));
	if (plan <= 0)
		return;
	const string chosen = parts[2];
	const array<string>@ ids = chosen.split(",");
	array<Id> agreed;
	for (uint i = 0; i < ids.length(); ++i) {
		const Id id = Id(parseInt(ids[i]));
		if (agreed.find(id) >= 0)
			return;
		agreed.insertLast(id);
	}
	if (agreed.length() < 2)
		return;
	bool valid = false;
	for (uint i = 0; i < groups.length(); ++i) {
		uint members = 0;
		for (uint j = 0; j < agreed.length(); ++j) {
			if (groups[i].find(agreed[j]) >= 0)
				++members;
		}
		if (members == agreed.length()) {
			valid = true;
			break;
		}
	}
	if (!valid)
		return;
	if (phase == "offer" || phase == "join" || phase == "counter" || phase == "confirm") {
		ai.CallUI(channel + phase + ":" + plan + ":" + chosen);
	} else if (phase == "claim") {
		operation = plan;
		claimedAt = ai.frame;
		for (uint i = 0; i < agreed.length(); ++i) {
			if (ai.UnitControl(agreed[i], false))
				detached.insertLast(agreed[i]);
		}
		if (detached.length() != agreed.length()
				|| ai.CallUI(channel + "claim:" + plan + ":" + chosen) != "ok") {
			ai.CallUI(channel + "decline:" + plan + ":" + chosen);
			Release();
		}
	}
}

} // namespace Coordination
