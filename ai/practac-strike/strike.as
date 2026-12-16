#include "../__shared__/task.as"
#include "../__shared__/unit.as"

namespace AlliedStrike {

array<Id> aircraft;
array<Id> leased;
int operation = 0;
int requestedRevision = 0;
int claimFrame = 0;

bool Candidate(const string& in name)
{
    return name == "armliche" || name == "armpeep" || name == "armawac"
        || name == "corfink" || name == "corawac" || name == "legwhisper"
        || name == "armfig" || name == "armhawk" || name == "corveng"
        || name == "corvamp" || name == "legfig" || name == "legafigdef";
}

uint Role(const string& in name)
{
    if (name == "armliche")
        return 0;
    if (name == "armpeep" || name == "armawac" || name == "corfink" || name == "corawac" || name == "legwhisper")
        return 1;
    return 2;
}

void Finished(CCircuitUnit@ unit)
{
    if (Candidate(unit.circuitDef.GetName()))
        aircraft.insertLast(unit.id);
}

void Destroyed(CCircuitUnit@ unit)
{
    const int index = aircraft.find(unit.id);
    if (index >= 0)
        aircraft.removeAt(index);
}

bool Available(Id id)
{
    CCircuitUnit@ unit = ai.GetTeamUnit(id);
    return unit !is null && unit.task !is null
        && unit.task.GetType() == Task::Type::FIGHTER;
}

void Release()
{
    uint returned = 0;
    for (uint i = 0; i < leased.length(); ++i) {
        if (ai.GetTeamUnit(leased[i]) !is null && ai.UnitControl(leased[i], true))
            ++returned;
    }
    AiLog("PTSTRIKE_RETURN " + ai.teamId + " " + operation + " " + ai.frame + " " + returned);
    leased.resize(0);
    operation = 0;
    requestedRevision = 0;
}

void Update()
{
    if (ai.GetGameRulesParam("ptstrike_api", 0.f) != 1.f)
        return;

    const int id = int(ai.GetTeamRulesParam("ptstrike_plan", 0.f));
    const int revision = int(ai.GetTeamRulesParam("ptstrike_revision", 0.f));
    const int active = int(ai.GetTeamRulesParam("ptstrike_active", 0.f));
    if (operation > 0 && (id != operation || (active != operation && ai.frame - claimFrame >= 120))) {
        Release();
    }

    if (operation > 0) {
        if (id == operation && revision != requestedRevision) {
            requestedRevision = revision;
            ai.CallUI("pts1:ack:" + id + ":" + revision);
        }
        ai.CallUI("pts1:alive:" + operation + ":" + revision);
        return;
    }

    if (id > 0) {
        const string roster = ai.GetTeamRulesParam("ptstrike_roster", "");
        const array<string>@ ids = roster.split(",");
        array<Id> selected;
        for (uint i = 0; i < ids.length(); ++i) {
            const Id unit = Id(parseInt(ids[i]));
            if (aircraft.find(unit) < 0 || !Available(unit) || selected.find(unit) >= 0) {
                ai.CallUI("pts1:decline:" + id + ":" + revision);
                return;
            }
            selected.insertLast(unit);
        }
        if (selected.length() == 0)
            return;
        operation = id;
        requestedRevision = revision;
        claimFrame = ai.frame;
        for (uint i = 0; i < selected.length(); ++i) {
            if (ai.UnitControl(selected[i], false))
                leased.insertLast(selected[i]);
        }
        if (leased.length() == selected.length()) {
            ai.CallUI("pts1:claim:" + id + ":" + revision);
        } else {
            ai.CallUI("pts1:decline:" + id + ":" + revision);
            Release();
        }
        return;
    }

    // Advertise our own candidates. The synced planner verifies ownership,
    // health, and load state and keeps a fighter reserve with each donor.
    string roster;
    array<uint> count = {0, 0, 0};
    const array<uint> limit = {6, 4, 22};
    for (uint i = 0; i < aircraft.length(); ++i) {
        if (!Available(aircraft[i]))
            continue;
        const uint role = Role(ai.GetTeamUnit(aircraft[i]).circuitDef.GetName());
        if (count[role] >= limit[role])
            continue;
        roster += (roster.length() == 0 ? "" : ",") + aircraft[i];
        ++count[role];
    }
    ai.CallUI("pts1:pool:" + roster);
}

} // namespace AlliedStrike
