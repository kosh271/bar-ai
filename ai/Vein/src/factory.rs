//! Choose a production line from terrain access, metal access and starting depth.
//! The per-match and disk caches store map facts. Changing a weight file
//! therefore changes the decision without repeating the terrain surveys.

use crate::chokepoint::{self, Chokepoint, Limits};
use crate::native::Native;
use crate::strategy::{Cluster, Deposit, Point};
use crate::terrain::{Access, Movement, SLOPE_SQUARE, Terrain, percentile_90};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File, OpenOptions};
use std::hash::{DefaultHasher, Hash, Hasher};
use std::os::windows::fs::OpenOptionsExt;
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::Duration;

pub const WEIGHTS_FILE: &str = "factory-weights.json";
const DEFAULT_WEIGHTS: &str = include_str!("../package/factory-weights.json");

/// Ordered feature names matching [`Access::inputs`] for telemetry and UI.
pub const FACTORY_FEATURE_NAMES: [&str; 2] = ["terrain", "metal"];

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
pub enum FactoryKind {
    Vehicle,
    Bot,
    Air,
    Water,
}

/// Both ground classes use the same two inputs and coefficients.
pub type FactoryModel = crate::perceptron::Perceptron<2>;

/// Fall back to the weights compiled into the DLL on invalid user JSON.
pub fn default_model() -> FactoryModel {
    FactoryModel::parse(DEFAULT_WEIGHTS).expect("embedded factory weights must be valid")
}

/// Map rules take priority. The learned score resolves the middle band where
/// neither ground class reaches 70%, but bots still reach at least 30%.
#[cfg_attr(not(test), allow(dead_code))]
pub fn preference(
    wet_start: bool,
    vehicle: Access,
    bot: Access,
    model: &FactoryModel,
) -> [FactoryKind; 4] {
    preference_with_reason(wet_start, vehicle, bot, model).0
}

/// Choose opening factory preferences together with the rule/model reason.
pub fn preference_with_reason(
    wet_start: bool,
    vehicle: Access,
    bot: Access,
    model: &FactoryModel,
) -> ([FactoryKind; 4], &'static str) {
    use FactoryKind::{Air, Bot, Vehicle, Water};
    let (ground, reason) = if vehicle.terrain >= 0.70 {
        ([Vehicle, Bot, Air], "vehicle_terrain >= 0.70")
    } else if bot.terrain >= 0.70 {
        ([Bot, Vehicle, Air], "bot_terrain >= 0.70")
    } else if bot.terrain < 0.30 {
        ([Air, Bot, Vehicle], "bot_terrain < 0.30")
    } else if model.score(vehicle.inputs()) > model.score(bot.inputs()) {
        ([Vehicle, Bot, Air], "perceptron_middle_band_vehicle")
    } else {
        ([Bot, Vehicle, Air], "perceptron_middle_band_bot")
    };
    let prefs = if wet_start {
        [Water, ground[0], ground[1], ground[2]]
    } else {
        [ground[0], ground[1], ground[2], Water]
    };
    let reason = if wet_start { "wet_start" } else { reason };
    (prefs, reason)
}

#[derive(Clone, Copy)]
struct Cohort {
    units: usize,
    p90: Movement,
}

/// Collect unique regular units from all factions' legal factory menus before
/// selecting a representative movement profile.
fn cohort(ai: &Native, class: i32, factories: [&str; 2]) -> Option<Cohort> {
    // Use the engine's Tank and KBot classes to exclude other types that share
    // these factories. Count each regular BAR factory unit once.
    let units: BTreeSet<_> = ["arm", "cor", "leg"]
        .into_iter()
        .flat_map(|prefix| {
            factories
                .into_iter()
                .filter_map(move |suffix| ai.def(&format!("{prefix}{suffix}")))
                .flat_map(|factory| ai.build_options(factory))
        })
        .collect();
    let mut movers: Vec<_> = units
        .into_iter()
        .filter_map(|def| ai.movement(def, class))
        .collect();
    let p90 = percentile_90(&mut movers)?;
    Some(Cohort {
        units: movers.len(),
        p90,
    })
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, Hash, Ord, PartialEq, PartialOrd, Serialize)]
struct SurveyKey {
    map: (i32, i32),
    start: (u32, u32),
    layout: u64,
    movement: [(u32, u32); 2],
}

impl SurveyKey {
    fn new(
        map: (i32, i32),
        start: Point,
        deposits: &[Deposit],
        clusters: &[Cluster],
        cohorts: [Cohort; 2],
    ) -> Self {
        let mut hash = DefaultHasher::new();
        clusters.len().hash(&mut hash);
        for cluster in clusters {
            cluster.deposits.len().hash(&mut hash);
            for &index in &cluster.deposits {
                let point = deposits[index].point;
                (point.x.to_bits(), point.z.to_bits()).hash(&mut hash);
            }
        }
        Self {
            map,
            start: (
                (start.x / SLOPE_SQUARE as f32) as u32,
                (start.z / SLOPE_SQUARE as f32) as u32,
            ),
            layout: hash.finish(),
            movement: cohorts.map(|cohort| {
                (
                    cohort.p90.max_slope.to_bits(),
                    cohort.p90.max_depth.to_bits(),
                )
            }),
        }
    }

    fn filename(self) -> String {
        let mut hash = DefaultHasher::new();
        self.hash(&mut hash);
        format!("cache/Vein/factory-survey-v2-{:016x}.json", hash.finish())
    }
}

#[derive(Deserialize, Serialize)]
struct SavedSurvey {
    key: SurveyKey,
    access: [Access; 2],
}

struct SurveyCache {
    map: (i32, i32),
    cohorts: [Cohort; 2],
    results: BTreeMap<SurveyKey, [Access; 2]>,
    chokes: BTreeMap<ChokeKey, [Vec<Chokepoint>; 2]>,
}

static SURVEYS: Mutex<Option<SurveyCache>> = Mutex::new(None);

fn persistent_path(ai: &Native, filename: &str) -> Option<PathBuf> {
    if let Some(path) = std::env::var_os("VEIN_FACTORY_CACHE") {
        let directory = PathBuf::from(path);
        fs::create_dir_all(&directory).ok()?;
        return Some(directory.join(filename.rsplit('/').next()?));
    }
    ai.cache_path(filename, true)
}

/// Serialize concurrent measurements for one disk key. The returned file keeps
/// the Windows lock alive until the local variable goes out of scope.
fn acquire_cache(path: &std::path::Path) -> std::io::Result<File> {
    let name = path.with_extension("lock");
    // An exclusive Windows file handle is released even when an engine exits
    // mid-survey. Parallel engine runs wait for the writer for this one key.
    loop {
        match OpenOptions::new()
            .create(true)
            .truncate(false)
            .write(true)
            .share_mode(0)
            .open(&name)
        {
            Err(error) if error.raw_os_error() == Some(32) => {
                std::thread::sleep(Duration::from_millis(10))
            }
            result => return result,
        }
    }
}

struct SurveyDisk {
    path: Option<PathBuf>,
    read_path: Option<PathBuf>,
    lock: Option<File>,
}

impl SurveyDisk {
    fn open(ai: &Native, filename: &str, map: (i32, i32)) -> Self {
        let valid = map.0 != 0 && map.1 != 0;
        let path = valid.then(|| persistent_path(ai, filename)).flatten();
        let lock = path.as_deref().and_then(|path| acquire_cache(path).ok());
        let read_path = path
            .as_ref()
            .filter(|path| path.is_file())
            .cloned()
            .or_else(|| valid.then(|| ai.cache_path(filename, false)).flatten());
        Self {
            path,
            read_path,
            lock,
        }
    }

    fn read<T: DeserializeOwned>(&self) -> Option<T> {
        fs::read(self.read_path.as_ref()?)
            .ok()
            .and_then(|bytes| serde_json::from_slice(&bytes).ok())
    }

    fn save(&self, value: &impl Serialize) {
        let (Some(path), Some(_)) = (&self.path, &self.lock) else {
            return;
        };
        let temp = path.with_extension(format!("{}.tmp", std::process::id()));
        if let Ok(bytes) = serde_json::to_vec(value) {
            if fs::write(&temp, bytes)
                .and_then(|()| fs::rename(&temp, path))
                .is_err()
            {
                let _ = fs::remove_file(&temp);
            }
        }
    }
}

/// Memoize by map, starting cell, deposit layout and movement profiles. Keep the
/// raw measurements independent of the current factory weights.
fn survey_access(
    ai: &Native,
    terrain: Option<&Terrain>,
    start: Point,
    deposits: &[Deposit],
    clusters: &[Cluster],
) -> Option<([Cohort; 2], [Access; 2])> {
    let map = ai.terrain_identity();
    let mut cache = SURVEYS.lock().ok()?;
    if cache.as_ref().is_none_or(|cache| cache.map != map) {
        *cache = Some(SurveyCache {
            map,
            cohorts: [
                cohort(ai, 0, ["vp", "avp"])?,
                cohort(ai, 1, ["lab", "alab"])?,
            ],
            results: BTreeMap::new(),
            chokes: BTreeMap::new(),
        });
    }
    let cache = cache.as_mut()?;
    let key = SurveyKey::new(map, start, deposits, clusters, cache.cohorts);
    if let Some(&access) = cache.results.get(&key) {
        ai.log("factory survey cache hit (memory)");
        return Some((cache.cohorts, access));
    }

    let disk = SurveyDisk::open(ai, &key.filename(), map);
    let from_disk = disk
        .read::<SavedSurvey>()
        .filter(|saved| {
            saved.key == key
                && saved.access.iter().all(|access| {
                    (0.0..=1.0).contains(&access.terrain)
                        && (0.0..=1.0).contains(&access.metal)
                        && access.travel.is_finite()
                        && access.travel >= 0.0
                        && access.reachable_clusters <= clusters.len()
                })
        })
        .map(|saved| saved.access);
    let access = if let Some(access) = from_disk {
        ai.log("factory survey cache hit (disk)");
        access
    } else {
        let terrain = terrain?;
        let access = cache
            .cohorts
            .map(|cohort| terrain.measure(start, cohort.p90, deposits, clusters));
        ai.log("factory survey measured accessibility");
        disk.save(&SavedSurvey { key, access });
        access
    };
    cache.results.insert(key, access);
    Some((cache.cohorts, access))
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, Hash, Ord, PartialEq, PartialOrd, Serialize)]
struct ChokeKey {
    map: (i32, i32),
    deposits: u64,
    movement: [(u32, u32); 2],
}

#[derive(Deserialize, Serialize)]
struct SavedChokes {
    key: ChokeKey,
    reports: [Vec<Chokepoint>; 2],
}

/// Retain the high-impact passages for local defense. Both ground
/// classes matter because an opponent may choose a different factory.
/// Only the small, bounded list is copied from the shared cache.
fn report_chokepoints(
    ai: &Native,
    terrain: Option<&Terrain>,
    deposits: &[Deposit],
) -> Vec<Chokepoint> {
    let Ok(mut cache) = SURVEYS.lock() else {
        return Vec::new();
    };
    let Some(cache) = cache.as_mut() else {
        return Vec::new();
    };
    let mut hash = DefaultHasher::new();
    for deposit in deposits {
        (
            deposit.point.x.to_bits(),
            deposit.point.z.to_bits(),
            deposit.income.to_bits(),
        )
            .hash(&mut hash);
    }
    let key = ChokeKey {
        map: cache.map,
        deposits: hash.finish(),
        movement: cache
            .cohorts
            .map(|c| (c.p90.max_slope.to_bits(), c.p90.max_depth.to_bits())),
    };
    let reports = match cache.chokes.entry(key) {
        std::collections::btree_map::Entry::Occupied(entry) => entry.into_mut(),
        std::collections::btree_map::Entry::Vacant(entry) => {
            let mut hash = DefaultHasher::new();
            key.hash(&mut hash);
            let disk = SurveyDisk::open(
                ai,
                &format!("cache/Vein/chokepoints-v1-{:016x}.json", hash.finish()),
                key.map,
            );
            let saved =
                if let Some(saved) = disk.read::<SavedChokes>().filter(|saved| saved.key == key) {
                    ai.log("chokepoint survey cache hit (disk)");
                    saved
                } else {
                    let Some(terrain) = terrain else {
                        return Vec::new();
                    };
                    let reports = cache.cohorts.map(|cohort| {
                        chokepoint::identify(terrain, cohort.p90, deposits, Limits::default())
                    });
                    let saved = SavedChokes { key, reports };
                    disk.save(&saved);
                    ai.log("chokepoint survey measured ground passages");
                    saved
                };
            entry.insert(saved.reports)
        }
    };
    for (label, reports) in ["vehicles", "bots"].into_iter().zip(reports.iter()) {
        ai.log(&format!(
            "chokepoint survey {label} candidates={}",
            reports.len()
        ));
        for choke in reports.iter().take(3) {
            let closure = choke.detour.map_or_else(
                || "disconnects".to_owned(),
                |extra| format!("detour+{extra:.0}"),
            );
            ai.log(&format!(
                "chokepoint {label} at=({:.0},{:.0}) width={:.0} approach=({:.0},{:.0})/({:.0},{:.0}) area={:.0}/{:.0} metal={:.2}/{:.2} closure={closure} score={:.3}",
                choke.center.x, choke.center.z, choke.width,
                choke.anchors[0].x, choke.anchors[0].z, choke.anchors[1].x, choke.anchors[1].z,
                choke.approaches[0].area, choke.approaches[1].area,
                choke.approaches[0].metal_income, choke.approaches[1].metal_income, choke.score,
            ));
        }
    }
    reports
        .iter()
        .flatten()
        .filter(|choke| choke.detour.is_none_or(|extra| extra >= choke.width))
        .copied()
        .collect()
}

/// Return both parts of the startup analysis together. Keeping their
/// ownership here means cache locks are released before construction.
pub struct MapSurvey {
    pub preferences: [FactoryKind; 4],
    pub passages: Vec<Chokepoint>,
    pub vehicle_access: Option<Access>,
    pub bot_access: Option<Access>,
    pub movements: Option<[Movement; 2]>,
    pub wet_start: bool,
    pub reason: &'static str,
}

/// Reuse the match's terrain snapshot for both startup analyses. Only
/// the small derived summaries survive in the cross-instance cache.
pub fn survey(
    ai: &Native,
    terrain: Option<&Terrain>,
    model: &FactoryModel,
    start: Point,
    deposits: &[Deposit],
    clusters: &[Cluster],
) -> MapSurvey {
    use FactoryKind::{Air, Bot, Vehicle, Water};
    let wet_start = ai.elevation(start) < 0.0;
    let Some((cohorts, access)) = survey_access(ai, terrain, start, deposits, clusters) else {
        ai.log("factory survey lacks terrain or movement data");
        let preferences = if wet_start {
            [Water, Bot, Vehicle, Air]
        } else {
            [Bot, Vehicle, Air, Water]
        };
        return MapSurvey {
            preferences,
            passages: Vec::new(),
            vehicle_access: None,
            bot_access: None,
            movements: None,
            wet_start,
            reason: if wet_start {
                "wet_start_no_terrain"
            } else {
                "fallback_no_terrain"
            },
        };
    };
    for ((label, cohort), access) in ["vehicles", "bots"].into_iter().zip(cohorts).zip(access) {
        ai.log(&format!(
            "factory survey {label} units={} p90_slope={:.4} p90_depth={:.1} terrain={:.3} metal={:.3} clusters={}/{} travel={:.0} score={:.3}",
            cohort.units, cohort.p90.max_slope, cohort.p90.max_depth, access.terrain, access.metal,
            access.reachable_clusters, clusters.len(), access.travel, model.score(access.inputs()),
        ));
    }
    let (preferences, reason) = preference_with_reason(wet_start, access[0], access[1], model);
    MapSurvey {
        preferences,
        passages: report_chokepoints(ai, terrain, deposits),
        vehicle_access: Some(access[0]),
        bot_access: Some(access[1]),
        movements: Some([cohorts[0].p90, cohorts[1].p90]),
        wet_start,
        reason,
    }
}

#[cfg(test)]
mod tests {
    use super::{FactoryKind::*, *};

    fn input(terrain: f32, metal: f32) -> Access {
        Access {
            terrain,
            metal,
            ..Access::default()
        }
    }

    #[test]
    fn factory_thresholds_and_water_precedence() {
        let model = default_model();
        let choose = |wet, v, b| preference(wet, input(v, 0.0), input(b, 1.0), &model)[0];
        assert_eq!(choose(false, 0.70, 0.99), Vehicle);
        assert_eq!(choose(false, 0.69, 0.70), Bot);
        assert_eq!(choose(false, 0.20, 0.299), Air);
        assert_eq!(choose(false, 0.20, 0.30), Bot);
        assert_eq!(choose(true, 0.99, 0.99), Water);
    }

    #[test]
    fn the_same_middle_band_changes_choice_when_the_weights_change() {
        let vehicle = input(0.60, 0.10);
        let bot = input(0.40, 0.90);
        let terrain_only = FactoryModel::parse(
            r#"{"layers":[{"weights":[[1,0]],"bias":[0],"activation":"linear"}]}"#,
        )
        .unwrap();
        assert_eq!(preference(false, vehicle, bot, &terrain_only)[0], Vehicle);
        assert_eq!(preference(false, vehicle, bot, &default_model())[0], Bot);
    }

    #[test]
    fn cache_key_uses_the_start_cell_and_movement_limits() {
        let vehicle = Cohort {
            units: 10,
            p90: Movement {
                max_slope: 0.15,
                max_depth: 20.0,
            },
        };
        let bot = Cohort {
            units: 10,
            p90: Movement {
                max_slope: 0.40,
                max_depth: 20.0,
            },
        };
        let key = |x, cohorts| SurveyKey::new((1, 2), Point { x, z: 8.0 }, &[], &[], cohorts);
        assert_eq!(key(2.0, [vehicle, bot]), key(15.0, [vehicle, bot]));
        assert_ne!(key(2.0, [vehicle, bot]), key(16.0, [vehicle, bot]));
        assert_ne!(key(2.0, [vehicle, bot]), key(2.0, [bot, bot]));
    }
}
