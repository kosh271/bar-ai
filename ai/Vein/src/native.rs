//! Engine queries, map data and typed native orders for the pinned Recoil ABI.

use crate::callbacks::Callbacks;
use crate::egress::Surface;
use crate::placement::{ExitMovement, Rect};
use crate::strategy::{Deposit, Point};
use crate::terrain::{Hull, Movement, Terrain};
use std::cell::RefCell;
use std::collections::BTreeMap;
use std::ffi::{CStr, CString, c_char, c_void};
use std::path::PathBuf;
use std::ptr::{null, null_mut};

/// One live instance in this match. Recoil can reuse this number after death.
pub type UnitId = i32;
/// An entry in the match's unit catalog, shared by all instances of a model.
/// Both aliases are integers at the C boundary. Keep their roles distinct.
pub type DefId = i32;
type ListUnits = unsafe extern "C" fn(i32, *mut i32, i32) -> i32;
const RECOIL_VERSION: &str = "2026.09.03";
const COMMAND_TO_ID_ENGINE: i32 = -1;
const COMMAND_UNIT_BUILD: i32 = 35;
const COMMAND_UNIT_STOP: i32 = 36;
const COMMAND_UNIT_WAIT: i32 = 37;
const COMMAND_UNIT_MOVE: i32 = 42;
const COMMAND_UNIT_FIGHT: i32 = 44;
const COMMAND_UNIT_ATTACK: i32 = 45;
const COMMAND_UNIT_GUARD: i32 = 47;
const COMMAND_UNIT_REPAIR: i32 = 51;
const COMMAND_UNIT_RECLAIM_FEATURE: i32 = 82;
const CMD_WAIT: i32 = 5;
const CMD_REPAIR: i32 = 40;
const SHIFT: i16 = 1 << 5;

#[repr(C)]
pub struct InitEvent {
    pub id: i32,
    pub callbacks: *const c_void,
    pub saved_game: bool,
}

#[repr(C)]
struct Order {
    unit: UnitId,
    group: i32,
    options: i16,
    timeout: i32,
}

impl Order {
    fn new(unit: UnitId) -> Self {
        Self {
            unit,
            group: -1,
            options: 0,
            timeout: i32::MAX,
        }
    }

    fn queued(unit: UnitId, append: bool) -> Self {
        let mut order = Self::new(unit);
        if append {
            order.options = SHIFT;
        }
        order
    }
}

#[repr(C)]
struct BuildOrder {
    order: Order,
    def: DefId,
    pos: *mut f32,
    facing: i32,
}

#[repr(C)]
struct TargetOrder {
    order: Order,
    // The command number selects the namespace (unit or feature).
    target: i32,
}

#[repr(C)]
struct MoveOrder {
    order: Order,
    pos: *mut f32,
}

#[derive(Clone, Copy)]
pub struct Site {
    pub point: Point,
    pub facing: i32,
}

#[derive(Clone, Copy)]
pub struct Unit {
    pub id: UnitId,
    pub def: DefId,
    pub point: Point,
    pub ready: bool,
}

#[derive(Clone, Copy, Debug, Default)]
pub struct CombatProfile {
    pub range: f32,
    pub dps: f32,
    pub laser_dps: f32,
    /// Damage from Cannon shells, whose reach grows when firing downhill.
    pub ballistic_dps: f32,
    /// The part of `ballistic_dps` lobbed on a high arc, over hills.
    pub lobbed_dps: f32,
}

struct WeaponProfile {
    range: f32,
    dps_by_armor: Vec<f32>,
    only_targets: i32,
    laser: bool,
    ballistic: bool,
    lobbed: bool,
}

#[derive(Default)]
struct UnitDefCache {
    weapons: BTreeMap<DefId, Vec<WeaponProfile>>,
    combat: BTreeMap<(DefId, Option<DefId>), CombatProfile>,
    economy: BTreeMap<DefId, f32>,
    commanders: BTreeMap<DefId, bool>,
}

/// A snapshot of current ally-team ground vision, sampled once for a set of points.
pub struct LineOfSight {
    values: Vec<i32>,
    columns: usize,
    rows: usize,
    cell_size: f32,
    map_size: Point,
}

impl LineOfSight {
    pub fn contains(&self, point: Point) -> bool {
        if !point.on_map(self.map_size) {
            return false;
        }
        let x = (point.x / self.cell_size) as usize;
        let z = (point.z / self.cell_size) as usize;
        self.values[z.min(self.rows - 1) * self.columns + x.min(self.columns - 1)] > 0
    }
}

pub struct Native {
    callbacks: Callbacks,
    definitions: RefCell<UnitDefCache>,
    pub id: i32,
    pub metal: i32,
    pub energy: i32,
}

impl Native {
    pub fn connect(event: &InitEvent) -> Result<Self, String> {
        if event.callbacks.is_null() {
            return Err("Recoil supplied no native AI callbacks".into());
        }
        let callbacks = Callbacks::from_engine()?;
        let version = Self::read_string(unsafe { (callbacks.sync_version)(event.id) });
        if version != RECOIL_VERSION {
            return Err(format!(
                "requires Recoil {RECOIL_VERSION}, found {version:?}"
            ));
        }
        let metal = unsafe { (callbacks.resource)(event.id, c"Metal".as_ptr()) };
        let energy = unsafe { (callbacks.resource)(event.id, c"Energy".as_ptr()) };
        if metal < 0 || energy < 0 {
            return Err("Recoil did not provide Metal and Energy resource IDs".into());
        }
        Ok(Self {
            callbacks,
            definitions: RefCell::default(),
            id: event.id,
            metal,
            energy,
        })
    }

    fn cb(&self) -> &Callbacks {
        &self.callbacks
    }

    fn read_string(value: *const c_char) -> String {
        if value.is_null() {
            return String::new();
        }
        unsafe { CStr::from_ptr(value) }
            .to_string_lossy()
            .into_owned()
    }

    pub fn option(&self, key: &CStr) -> String {
        Self::read_string(unsafe { (self.cb().option)(self.id, key.as_ptr()) })
    }

    pub fn config(&self, name: &str) -> std::io::Result<String> {
        let name = CString::new(name).map_err(std::io::Error::other)?;
        let mut path = [0; 4096];
        let found = unsafe {
            (self.cb().locate_config)(
                self.id,
                path.as_mut_ptr(),
                path.len() as i32,
                name.as_ptr(),
                false,
                false,
                false,
                false,
            )
        };
        if !found {
            return Err(std::io::Error::new(
                std::io::ErrorKind::NotFound,
                "profile file not found",
            ));
        }
        std::fs::read_to_string(Self::read_string(path.as_ptr()))
    }

    pub fn cache_path(&self, relative: &str, write: bool) -> Option<PathBuf> {
        let name = CString::new(relative).ok()?;
        let mut path = [0; 4096];
        let found = unsafe {
            (self.cb().locate_data)(
                self.id,
                path.as_mut_ptr(),
                path.len() as i32,
                name.as_ptr(),
                write,
                write,
                false,
            )
        };
        found.then(|| PathBuf::from(Self::read_string(path.as_ptr())))
    }

    pub fn terrain_identity(&self) -> (i32, i32) {
        unsafe {
            (
                (self.cb().map_hash)(self.id),
                (self.cb().game_hash)(self.id),
            )
        }
    }

    pub fn log(&self, message: &str) {
        if let Ok(message) = CString::new(format!("Vein | {message} [ai={}]", self.id)) {
            unsafe { (self.cb().log)(self.id, message.as_ptr()) };
        }
    }

    pub fn setup_script(&self) -> String {
        Self::read_string(unsafe { (self.cb().setup_script)(self.id) })
    }

    pub fn my_ally(&self) -> i32 {
        unsafe { (self.cb().my_ally)(self.id) }
    }

    pub fn opposing_allies(&self, own_ally: i32) -> Vec<i32> {
        let count = unsafe { (self.cb().team_count)(self.id) };
        (0..count)
            .map(|team| unsafe { (self.cb().team_ally)(self.id, team) })
            .filter(|&ally| {
                ally != own_ally && !unsafe { (self.cb().allied)(self.id, own_ally, ally) }
            })
            .collect()
    }

    pub fn map_size(&self) -> Point {
        Point {
            x: 8.0 * unsafe { (self.cb().map_width)(self.id) } as f32,
            z: 8.0 * unsafe { (self.cb().map_height)(self.id) } as f32,
        }
    }

    pub fn line_of_sight(&self) -> Option<LineOfSight> {
        let mip = u32::try_from(unsafe { (self.cb().los_level)(self.id) }).ok()?;
        let step = 1_usize.checked_shl(mip)?;
        let width = usize::try_from(unsafe { (self.cb().map_width)(self.id) }).ok()?;
        let height = usize::try_from(unsafe { (self.cb().map_height)(self.id) }).ok()?;
        let columns = (width / step).max(1);
        let rows = (height / step).max(1);
        let count = i32::try_from(columns.checked_mul(rows)?).ok()?;
        let read = self.cb().los_map;
        if unsafe { read(self.id, null_mut(), 0) } != count {
            return None;
        }
        let mut values = vec![0; count as usize];
        (unsafe { read(self.id, values.as_mut_ptr(), count) } == count).then_some(LineOfSight {
            values,
            columns,
            rows,
            cell_size: 8.0 * step as f32,
            map_size: self.map_size(),
        })
    }

    pub fn terrain(&self) -> Option<Terrain> {
        let width = usize::try_from(unsafe { (self.cb().map_width)(self.id) }).ok()?;
        let height = usize::try_from(unsafe { (self.cb().map_height)(self.id) }).ok()?;
        let read = |get: unsafe extern "C" fn(i32, *mut f32, i32) -> i32, count: usize| {
            let count = i32::try_from(count).ok()?;
            if unsafe { get(self.id, null_mut(), 0) } != count {
                return None;
            }
            let mut values = vec![0.0; count as usize];
            (unsafe { get(self.id, values.as_mut_ptr(), count) } == count).then_some(values)
        };
        let heights = read(self.cb().height_map, width.checked_mul(height)?)?;
        let slopes = read(self.cb().slope_map, (width / 2).checked_mul(height / 2)?)?;
        Terrain::from_recoil(width, height, &heights, &slopes)
    }

    pub fn movement(&self, def: DefId, class: i32) -> Option<Movement> {
        if self.movement_class(def) != Some(class) {
            return None;
        }
        let name = Self::read_string(unsafe { (self.cb().movement_name)(self.id, def) })
            .to_ascii_lowercase();
        let category = if class == 0 { "tank" } else { "bot" };
        let (modifier, _) = name.split_once(category)?;
        // BAR prefixes regular movers with weight or upright labels. Exclude
        // specialist amphibious, underwater, and all-terrain movement.
        if !modifier
            .chars()
            .all(|letter| matches!(letter, 's' | 'm' | 'h' | 'v'))
        {
            return None;
        }
        self.movement_limits(def)
    }

    pub fn flies(&self, def: DefId) -> bool {
        def > 0 && unsafe { (self.cb().flies)(self.id, def) }
    }

    pub fn movement_class(&self, def: DefId) -> Option<i32> {
        (def > 0 && !self.flies(def) && unsafe { (self.cb().has_move_data)(self.id, def) })
            .then(|| unsafe { (self.cb().movement_class)(self.id, def) })
    }

    pub fn movement_limits(&self, def: DefId) -> Option<Movement> {
        if def <= 0 || !unsafe { (self.cb().has_move_data)(self.id, def) } {
            return None;
        }
        let max_slope = unsafe { (self.cb().max_slope)(self.id, def) };
        let max_depth = unsafe { (self.cb().max_depth)(self.id, def) };
        (max_slope.is_finite() && max_depth.is_finite()).then_some(Movement {
            max_slope,
            max_depth,
        })
    }

    fn rule(&self, name: &CStr) -> f32 {
        unsafe { (self.cb().rule)(self.id, name.as_ptr(), f32::NAN) }
    }

    /// Read BAR's named spots first. A count of -1 means the game has no
    /// *list* of spots, which also happens on maps with continuous metal.
    /// For those maps we sample Recoil's metal grid, keeping enough room
    /// between candidates to build the rest of the base.
    /// Each returned income is scaled to this faction's basic extractor.
    pub fn deposits(&self, extractor: DefId) -> (&'static str, Vec<Deposit>) {
        let count = self.rule(c"mex_count");
        let depth = self.extraction_depth(extractor);
        if count > 0.0 {
            let read = |key, i| self.rule(&CString::new(format!("mex_{key}{i}")).unwrap());
            let spots = (1..=(count as usize).min(10_000))
                .map(|i| Deposit {
                    point: Point {
                        x: read("x", i),
                        z: read("z", i),
                    },
                    income: depth * read("metal", i),
                })
                .collect();
            return ("BAR deposits", self.valid_deposits(spots));
        }
        if count == -1.0 {
            if let Some(spots) = self.continuous_metal(depth) {
                return ("Recoil metal grid", self.valid_deposits(spots));
            }
        }
        // Older BAR versions may omit the rule. Recoil stores yield in
        // the Y component of its resource-spot triples.
        let find = self.cb().resource_spots;
        let size = unsafe { find(self.id, self.metal, null_mut(), 0) }.clamp(0, 30_000);
        let mut triples = vec![0.0; size as usize];
        let copied =
            unsafe { find(self.id, self.metal, triples.as_mut_ptr(), size) }.clamp(0, size);
        let spots = triples[..copied as usize]
            .chunks_exact(3)
            .map(|p| Deposit {
                point: Point { x: p[0], z: p[2] },
                income: depth * p[1],
            })
            .collect();
        ("Recoil resource map", self.valid_deposits(spots))
    }

    /// Read one 16-bit sample per 16 x 16 world square. Check the engine's
    /// reported size before allocating the buffer passed across the C ABI.
    /// A valid grid of all zeros is distinct from an unavailable grid.
    fn continuous_metal(&self, depth: f32) -> Option<Vec<Deposit>> {
        let size = self.map_size();
        let width = size.x as usize / 16;
        let height = size.z as usize / 16;
        let read = self.cb().resource_cells;
        let count = unsafe { read(self.id, self.metal, null_mut(), 0) };
        if count <= 0 || width.checked_mul(height)? != count as usize {
            return None;
        }
        let mut grid = vec![0_i16; count as usize];
        if unsafe { read(self.id, self.metal, grid.as_mut_ptr(), count) } != count {
            return None;
        }
        let scale = unsafe { (self.cb().resource_scale)(self.id, self.metal) };
        Some(crate::metal_map::sample(
            &grid,
            width,
            self.extractor_radius(),
            depth * scale,
        ))
    }

    /// All deposit sources share this sort order. The occupancy lookup
    /// binary-searches the X coordinate before checking exact distances.
    fn valid_deposits(&self, mut spots: Vec<Deposit>) -> Vec<Deposit> {
        let size = self.map_size();
        spots
            .retain(|spot| spot.point.on_map(size) && spot.income.is_finite() && spot.income > 0.0);
        spots.sort_by(|a, b| {
            a.point
                .x
                .total_cmp(&b.point.x)
                .then_with(|| a.point.z.total_cmp(&b.point.z))
        });
        spots.dedup_by(|a, b| a.point == b.point);
        spots
    }

    pub fn extractor_radius(&self) -> f32 {
        unsafe { (self.cb().extractor_radius)(self.id, self.metal) }
    }

    pub fn supports_wind(&self) -> bool {
        unsafe { (self.cb().max_wind)(self.id) > 0.0 }
    }

    pub fn average_wind(&self) -> f32 {
        unsafe { ((self.cb().min_wind)(self.id) + (self.cb().max_wind)(self.id)) * 0.5 }
    }

    pub fn supports_tide(&self) -> bool {
        unsafe { (self.cb().tide)(self.id) > 0.0 }
    }

    pub fn def(&self, name: &str) -> Option<DefId> {
        let name = CString::new(name).ok()?;
        let id = unsafe { (self.cb().def_by_name)(self.id, name.as_ptr()) };
        (id > 0).then_some(id)
    }

    pub fn name(&self, def: DefId) -> String {
        Self::read_string(unsafe { (self.cb().def_name)(self.id, def) })
    }

    pub fn cost(&self, def: DefId, resource: i32) -> f32 {
        unsafe { (self.cb().cost)(self.id, def, resource) }
    }

    pub fn is_extractor(&self, def: DefId) -> bool {
        def > 0 && self.extraction_depth(def) > 0.0
    }

    pub fn extraction_depth(&self, def: DefId) -> f32 {
        unsafe { (self.cb().extracts)(self.id, def, self.metal) }
    }

    /// Maximum construction reach in world units, from the builder's center.
    pub fn build_distance(&self, def: DefId) -> f32 {
        unsafe { (self.cb().build_distance)(self.id, def) }
    }

    pub fn build_time(&self, def: DefId, builder: DefId) -> f32 {
        unsafe {
            (self.cb().build_time)(self.id, def)
                / (self.cb().build_speed)(self.id, builder).max(1.0)
        }
    }

    pub fn speed(&self, def: DefId) -> f32 {
        unsafe { (self.cb().speed)(self.id, def) }
    }

    /// BAR prefixes commander names with the three-letter faction. Cache
    /// classification because the same visible unit is observed repeatedly.
    pub fn is_commander(&self, def: DefId) -> bool {
        *self
            .definitions
            .borrow_mut()
            .commanders
            .entry(def)
            .or_insert_with(|| {
                self.name(def).get(3..).is_some_and(|suffix| {
                    suffix == "com"
                        || suffix.strip_prefix("com").is_some_and(|level| {
                            !level.is_empty() && level.bytes().all(|b| b.is_ascii_digit())
                        })
                })
            })
    }

    /// Mobile constructors are economic opportunities, while a stationary
    /// builder belongs in the longer-lived economy map.
    pub fn mobile_builder(&self, def: DefId) -> bool {
        self.speed(def) > 0.0 && unsafe { (self.cb().builder)(self.id, def) }
    }

    pub fn is_factory(&self, def: DefId) -> bool {
        def > 0
            && self.speed(def) <= 0.0
            && unsafe { (self.cb().builder)(self.id, def) }
            && unsafe { (self.cb().build_options)(self.id, def, null_mut(), 0) > 0 }
    }

    pub fn combat_profile(&self, def: DefId) -> CombatProfile {
        self.combat_profile_for(def, None)
    }

    /// Use category and armor restrictions for a specific matchup. Both arguments
    /// are unit definitions. No live unit IDs enter the cache.
    pub fn combat_profile_against(&self, def: DefId, target: DefId) -> CombatProfile {
        self.combat_profile_for(def, Some(target))
    }

    fn combat_profile_for(&self, def: DefId, target: Option<DefId>) -> CombatProfile {
        if def <= 0 || target.is_some_and(|target| target <= 0) {
            return CombatProfile::default();
        }
        let key = (def, target);
        let mut definitions = self.definitions.borrow_mut();
        if let Some(&profile) = definitions.combat.get(&key) {
            return profile;
        }
        let target = target.map(|def| unsafe {
            let category = (self.cb().category)(self.id, def);
            let armor = (self.cb().armor_type)(self.id, def).max(0) as usize;
            (category, armor)
        });
        let weapons = definitions
            .weapons
            .entry(def)
            .or_insert_with(|| self.weapon_profiles(def));
        let mut profile = CombatProfile::default();
        for weapon in weapons {
            let dps = match target {
                Some((category, armor)) if category & weapon.only_targets != 0 => weapon
                    .dps_by_armor
                    .get(armor)
                    .copied()
                    .unwrap_or_else(|| weapon.dps_by_armor.first().copied().unwrap_or(0.0)),
                Some(_) => continue,
                None => weapon.dps_by_armor.iter().copied().fold(0.0, f32::max),
            };
            if dps > 0.0 {
                profile.range = profile.range.max(weapon.range);
                profile.dps += dps;
                if weapon.laser {
                    profile.laser_dps += dps;
                }
                if weapon.lobbed {
                    profile.lobbed_dps += dps;
                }
                if weapon.ballistic {
                    profile.ballistic_dps += dps;
                }
            }
        }
        definitions.combat.insert(key, profile);
        profile
    }

    fn weapon_profiles(&self, def: DefId) -> Vec<WeaponProfile> {
        let count = unsafe { (self.cb().weapon_mounts)(self.id, def) }.clamp(0, 512);
        (0..count)
            .filter_map(|mount| unsafe {
                let weapon = (self.cb().mount_weapon)(self.id, def, mount);
                if weapon < 0
                    || (self.cb().weapon_shield)(self.id, weapon)
                    || (self.cb().weapon_manual)(self.id, weapon)
                    || (self.cb().weapon_stockpile)(self.id, weapon)
                    || (self.cb().weapon_interceptor)(self.id, weapon) != 0
                {
                    return None;
                }
                let range = (self.cb().weapon_range)(self.id, weapon);
                let reload = (self.cb().weapon_reload)(self.id, weapon);
                if !range.is_finite() || !reload.is_finite() || range <= 0.0 || reload <= 0.0 {
                    return None;
                }
                let read_damage = self.cb().weapon_damage;
                let size = read_damage(self.id, weapon, null_mut(), 0).clamp(0, 2_048);
                let mut dps_by_armor = vec![0.0; size as usize];
                if read_damage(self.id, weapon, dps_by_armor.as_mut_ptr(), size) != size {
                    return None;
                }
                let salvo = (self.cb().weapon_salvo)(self.id, weapon).max(1) as f32;
                let projectiles = (self.cb().weapon_projectiles)(self.id, weapon).max(1) as f32;
                for damage in &mut dps_by_armor {
                    *damage = damage.max(0.0) * salvo * projectiles / reload;
                }
                let kind = Self::read_string((self.cb().weapon_type)(self.id, weapon));
                // Lightning is a beam in Recoil. LaserCannon is a fast bolt.
                let laser = matches!(
                    kind.as_str(),
                    "BeamLaser" | "LaserCannon" | "LightningCannon"
                );
                Some(WeaponProfile {
                    range,
                    dps_by_armor,
                    only_targets: (self.cb().mount_targets)(self.id, def, mount),
                    laser,
                    ballistic: kind == "Cannon",
                    // Recoil's value 1 always fires high. 2 leaves it to a
                    // toggle which starts low.
                    lobbed: kind == "Cannon" && (self.cb().weapon_trajectory)(self.id, weapon) == 1,
                })
            })
            .collect()
    }

    /// Replacement cost plus one minute of potential output, in metal equivalents.
    pub fn economy_value_at(&self, def: DefId, deposit_income: Option<f32>) -> f32 {
        if def <= 0 {
            return 0.0;
        }
        let estimate = *self
            .definitions
            .borrow_mut()
            .economy
            .entry(def)
            .or_insert_with(|| self.estimate_economy_value(def));
        if let Some(income) = deposit_income.filter(|v| v.is_finite() && *v > 0.0) {
            let rate = self.extraction_depth(def).max(0.0) * 1_000.0;
            (estimate + 60.0 * rate * (income - 2.0)).max(0.0)
        } else {
            estimate
        }
    }

    fn estimate_economy_value(&self, def: DefId) -> f32 {
        if self.speed(def) > 0.0 || self.flies(def) {
            return 0.0;
        }
        let production = |resource| unsafe {
            let make = (self.cb().resource_make)(self.id, def, resource);
            let activated_make = (self.cb().makes_resource)(self.id, def, resource);
            let upkeep = (self.cb().upkeep)(self.id, def, resource);
            (make + activated_make - upkeep).max(0.0)
        };
        let (wind, tide, metal_storage, energy_storage, builds) = unsafe {
            (
                (self.cb().wind_generator)(self.id, def, self.energy),
                (self.cb().tidal_generator)(self.id, def, self.energy),
                (self.cb().storage)(self.id, def, self.metal),
                (self.cb().storage)(self.id, def, self.energy),
                (self.cb().builder)(self.id, def) && (self.cb().build_speed)(self.id, def) > 0.0,
            )
        };
        let energy = production(self.energy)
            + self.average_wind().min(wind).max(0.0)
            + tide.max(0.0) * unsafe { (self.cb().tide)(self.id) };
        let metal = production(self.metal)
            + self.energy_conversion(def)
            + 2_000.0 * self.extraction_depth(def).max(0.0);
        let storage = metal_storage + energy_storage / 60.0;
        if energy <= 0.0 && metal <= 0.0 && storage <= 0.0 && !builds {
            return 0.0;
        }
        self.cost(def, self.metal).max(0.0)
            + self.cost(def, self.energy).max(0.0) / 60.0
            + 60.0 * metal
            + energy
    }

    fn energy_conversion(&self, def: DefId) -> f32 {
        let read = self.cb().custom_params;
        let size = unsafe { read(self.id, def, null_mut(), null_mut()) };
        // Recoil fills the whole map, so the buffers must use the exact size.
        if !(1..=4_096).contains(&size) {
            return 0.0;
        }
        let mut keys = vec![null(); size as usize];
        let mut values = vec![null(); size as usize];
        unsafe { read(self.id, def, keys.as_mut_ptr(), values.as_mut_ptr()) };
        let mut capacity = 0.0;
        let mut efficiency = 0.0;
        for (key, value) in keys.into_iter().zip(values) {
            let key = Self::read_string(key);
            let field = match key.as_str() {
                "energyconv_capacity" => &mut capacity,
                "energyconv_efficiency" => &mut efficiency,
                _ => continue,
            };
            *field = Self::read_string(value)
                .parse::<f32>()
                .ok()
                .filter(|value| value.is_finite() && *value > 0.0)
                .unwrap_or(0.0);
        }
        capacity * efficiency
    }

    pub fn footprint(&self, def: DefId, site: Site) -> Rect {
        let (x, z) = unsafe {
            (
                (self.cb().def_x)(self.id, def),
                (self.cb().def_z)(self.id, def),
            )
        };
        Rect::footprint(site, x, z)
    }

    pub fn factory_movers(&self, def: DefId) -> Vec<ExitMovement> {
        self.build_options(def)
            .into_iter()
            .filter_map(|def| unsafe {
                let flying = (self.cb().flies)(self.id, def);
                let ground = (self.cb().has_move_data)(self.id, def);
                if !flying && !ground {
                    return None;
                }
                let x = (self.cb().def_x)(self.id, def).max(if ground {
                    (self.cb().move_x)(self.id, def)
                } else {
                    0
                });
                let z = (self.cb().def_z)(self.id, def).max(if ground {
                    (self.cb().move_z)(self.id, def)
                } else {
                    0
                });
                Some(ExitMovement {
                    width: 8.0 * x.max(z) as f32,
                    surface: (!flying).then(|| Surface {
                        hull: Hull::from_class((self.cb().movement_class)(self.id, def)),
                        movement: Movement {
                            max_slope: (self.cb().max_slope)(self.id, def),
                            max_depth: (self.cb().max_depth)(self.id, def),
                        },
                    }),
                })
            })
            .collect()
    }

    pub fn structure_site(&self, unit: Unit) -> Site {
        Site {
            point: unit.point,
            facing: unsafe { (self.cb().facing)(self.id, unit.id) },
        }
    }

    /// Read the engine's spatial index in two passes. The second count is
    /// authoritative because only that many entries have been initialized.
    fn features_near(&self, origin: Point, radius: f32) -> Vec<i32> {
        let mut center = self.ground(origin);
        let read = self.cb().features;
        let count = unsafe {
            read(
                self.id,
                center.as_mut_ptr(),
                radius,
                false,
                null_mut(),
                i32::MAX,
            )
        }
        .clamp(0, 64_000);
        let mut ids = vec![0; count as usize];
        let copied = unsafe {
            read(
                self.id,
                center.as_mut_ptr(),
                radius,
                false,
                ids.as_mut_ptr(),
                count,
            )
        }
        .clamp(0, count);
        ids.truncate(copied as usize);
        ids
    }

    /// Iterate over reclaimable metal in the builder's immediate vicinity.
    /// Recoil reports full price on the definition and remaining fraction on
    /// the instance. Trees, depleted husks and unknown features are skipped.
    pub fn salvage(&self, builder: Unit) -> impl Iterator<Item = (i32, Point, f32)> + '_ {
        let radius = self.build_distance(builder.def) + 120.0;
        let size = self.map_size();
        let features = if unsafe { (self.cb().can_reclaim)(self.id, builder.def) } {
            self.features_near(builder.point, radius)
        } else {
            Vec::new()
        };
        features.into_iter().filter_map(move |id| unsafe {
            let def = (self.cb().feature_def)(self.id, id);
            if def < 0 || !(self.cb().reclaimable)(self.id, def) {
                return None;
            }
            let metal = (self.cb().feature_metal)(self.id, def, self.metal)
                * (self.cb().reclaim_left)(self.id, id).clamp(0.0, 1.0);
            if metal < 20.0 || !metal.is_finite() {
                return None;
            }
            let mut xyz = [f32::NAN; 3];
            (self.cb().feature_position)(self.id, id, xyz.as_mut_ptr());
            let point = Point {
                x: xyz[0],
                z: xyz[2],
            };
            (point.on_map(size) && point.distance(builder.point) <= radius)
                .then_some((id, point, metal))
        })
    }

    /// Footprints of known stationary units, friendly and enemy.
    pub fn structures(&self, origin: Point, radius: f32) -> Vec<Rect> {
        let size = self.map_size();
        self.unit_ids(self.cb().friendlies)
            .into_iter()
            .chain(self.unit_ids(self.cb().enemies))
            .filter_map(|id| {
                let def = unsafe { (self.cb().unit_def)(self.id, id) };
                if def <= 0 || self.speed(def) > 0.0 {
                    return None;
                }
                let point = self.point(id);
                (point.on_map(size) && point.distance(origin) <= radius).then(|| {
                    self.footprint(
                        def,
                        Site {
                            point,
                            facing: unsafe { (self.cb().facing)(self.id, id) },
                        },
                    )
                })
            })
            .collect()
    }

    /// Return the footprints of known stationary units and blocking features.
    pub fn blockers(&self, origin: Point, radius: f32) -> Vec<Rect> {
        let size = self.map_size();
        let mut result = self.structures(origin, radius);
        for id in self.features_near(origin, radius) {
            unsafe {
                let def = (self.cb().feature_def)(self.id, id);
                if def < 0 || !(self.cb().feature_blocks)(self.id, def) {
                    continue;
                }
                let mut pos = [f32::NAN; 3];
                (self.cb().feature_position)(self.id, id, pos.as_mut_ptr());
                let point = Point {
                    x: pos[0],
                    z: pos[2],
                };
                if point.on_map(size) {
                    result.push(Rect::footprint(
                        Site {
                            point,
                            facing: (self.cb().feature_facing)(self.id, id).into(),
                        },
                        (self.cb().feature_x)(self.id, def),
                        (self.cb().feature_z)(self.id, def),
                    ));
                }
            }
        }
        result
    }

    pub fn build_options(&self, def: DefId) -> Vec<DefId> {
        let read = self.cb().build_options;
        let count = unsafe { read(self.id, def, null_mut(), 0) }.clamp(0, 4_096);
        let mut defs = vec![0; count as usize];
        let copied = unsafe { read(self.id, def, defs.as_mut_ptr(), count) }.clamp(0, count);
        defs.truncate(copied as usize);
        defs
    }

    pub fn balance(&self, resource: i32) -> f32 {
        unsafe { (self.cb().balance)(self.id, resource) }
    }

    pub fn income(&self, resource: i32) -> f32 {
        unsafe { (self.cb().income)(self.id, resource) }
    }

    /// Current consumption per game second in the same units as income.
    pub fn usage(&self, resource: i32) -> f32 {
        unsafe { (self.cb().usage)(self.id, resource) }
    }

    /// Team storage ceiling, including storage contributed by structures.
    pub fn capacity(&self, resource: i32) -> f32 {
        unsafe { (self.cb().capacity)(self.id, resource) }
    }

    fn unit_ids(&self, read: ListUnits) -> Vec<UnitId> {
        let count = unsafe { read(self.id, null_mut(), i32::MAX) }.clamp(0, 64_000);
        let mut ids = vec![0; count as usize];
        let copied = unsafe { read(self.id, ids.as_mut_ptr(), count) }.clamp(0, count);
        ids.truncate(copied as usize);
        ids
    }

    pub fn point(&self, unit: UnitId) -> Point {
        let mut pos = [f32::NAN; 3];
        unsafe { (self.cb().position)(self.id, unit, pos.as_mut_ptr()) };
        Point {
            x: pos[0],
            z: pos[2],
        }
    }

    /// Current velocity on the ground plane in world units per second. Zero for
    /// a unit that is neither in sight nor on radar.
    pub fn velocity(&self, unit: UnitId) -> Point {
        // Recoil reports displacement per simulation frame, 30 to a second.
        let mut per_frame = [0.0_f32; 3];
        unsafe { (self.cb().velocity)(self.id, unit, per_frame.as_mut_ptr()) };
        Point {
            x: 30.0 * per_frame[0],
            z: 30.0 * per_frame[2],
        }
    }

    /// BAR names its diving movement classes UBOAT and EPICSUBMARINE.
    pub fn ship(&self, def: DefId) -> bool {
        self.movement_class(def).map(Hull::from_class) == Some(Hull::Ship)
    }

    pub fn submarine(&self, def: DefId) -> bool {
        if self.movement_class(def) != Some(3) {
            return false;
        }
        let name = Self::read_string(unsafe { (self.cb().movement_name)(self.id, def) })
            .to_ascii_lowercase();
        name.starts_with("uboat") || name.contains("submarine")
    }

    /// Snapshot all friendly units owned by this AI, including foundations. The
    /// Vec owns its data and remains valid after the native callback returns.
    pub fn team(&self) -> Vec<Unit> {
        self.unit_ids(self.cb().team)
            .into_iter()
            .filter_map(|id| self.observed_unit(id))
            .collect()
    }

    fn observed_unit(&self, id: UnitId) -> Option<Unit> {
        let def = unsafe { (self.cb().unit_def)(self.id, id) };
        (def > 0).then(|| Unit {
            id,
            def,
            point: self.point(id),
            ready: !unsafe { (self.cb().unfinished)(self.id, id) },
        })
    }

    /// Return typed contacts in line of sight. Target-by-ID decisions must use
    /// this view because radar positions alone do not identify a unit.
    pub fn visible_enemies(&self) -> Vec<Unit> {
        let size = self.map_size();
        self.unit_ids(self.cb().visible_enemies)
            .into_iter()
            .filter_map(|id| self.observed_unit(id))
            .filter(|unit| unit.point.on_map(size))
            .collect()
    }

    /// Include allied completed extractors to avoid claiming a teammate's
    /// deposit. Pending construction is tracked separately in the order ledger.
    pub fn extractor_positions(&self) -> Vec<Point> {
        self.unit_ids(self.cb().friendlies)
            .into_iter()
            .filter(|&id| {
                self.is_extractor(unsafe { (self.cb().unit_def)(self.id, id) })
                    && !unsafe { (self.cb().unfinished)(self.id, id) }
            })
            .map(|id| self.point(id))
            .collect()
    }

    /// Return approximate positions, including radar. Use only as a planning
    /// hint. A zero vector is the engine's unavailable position sentinel.
    pub fn enemies(&self) -> Vec<Point> {
        let size = self.map_size();
        self.unit_ids(self.cb().enemies)
            .into_iter()
            .map(|id| self.point(id))
            .filter(|p| *p != (Point { x: 0.0, z: 0.0 }) && p.on_map(size))
            .collect()
    }

    pub fn idle(&self, unit: Unit) -> bool {
        unit.ready && self.command_count(unit.id) == 0
    }

    pub fn command_count(&self, unit: UnitId) -> i32 {
        unsafe { (self.cb().commands)(self.id, unit) }
    }

    pub fn has_production(&self, unit: UnitId, def: DefId) -> bool {
        (0..self.command_count(unit))
            .any(|slot| unsafe { (self.cb().command_id)(self.id, unit, slot) } == -def)
    }

    pub fn waiting(&self, unit: UnitId) -> bool {
        self.command_count(unit) > 0
            && unsafe { (self.cb().command_id)(self.id, unit, 0) } == CMD_WAIT
    }

    pub fn toggle_wait(&self, unit: UnitId) -> bool {
        self.send(COMMAND_UNIT_WAIT, &mut Order::new(unit))
    }

    pub fn set_rally(&self, unit: UnitId, point: Point) -> bool {
        self.move_to(unit, point)
    }

    pub fn move_to(&self, unit: UnitId, point: Point) -> bool {
        self.order_position(COMMAND_UNIT_MOVE, unit, point)
    }

    pub fn fight_to(&self, unit: UnitId, point: Point) -> bool {
        self.order_position(COMMAND_UNIT_FIGHT, unit, point)
    }

    fn order_position(&self, topic: i32, unit: UnitId, point: Point) -> bool {
        if !point.on_map(self.map_size()) {
            return false;
        }
        let mut pos = self.ground(point);
        self.send(
            topic,
            &mut MoveOrder {
                order: Order::new(unit),
                pos: pos.as_mut_ptr(),
            },
        )
    }

    pub fn attack(&self, unit: UnitId, target: UnitId) -> bool {
        self.send(
            COMMAND_UNIT_ATTACK,
            &mut TargetOrder {
                order: Order::new(unit),
                target,
            },
        )
    }

    pub fn cancel_construction(
        &self,
        builder: UnitId,
        def: DefId,
        point: Point,
        target: Option<UnitId>,
    ) {
        if self.has_construction(builder, def, point, target) {
            self.stop(builder);
        }
    }

    pub fn has_construction(
        &self,
        builder: UnitId,
        def: DefId,
        point: Point,
        target: Option<UnitId>,
    ) -> bool {
        // Recoil may queue an internal move or reclaim in front of a build.
        // Stop only while the original build or its targeted repair is still queued.
        (0..self.command_count(builder)).any(|slot| {
            let command = unsafe { (self.cb().command_id)(self.id, builder, slot) };
            if command != -def && (command != CMD_REPAIR || target.is_none()) {
                return false;
            }
            let mut params = [0.0; 5];
            let count = unsafe {
                (self.cb().command_params)(
                    self.id,
                    builder,
                    slot,
                    params.as_mut_ptr(),
                    params.len() as i32,
                )
            };
            if command == CMD_REPAIR {
                matches!(count, 1 | 5) && target.is_some_and(|id| params[0] == id as f32)
            } else {
                count >= 3
                    && Point {
                        x: params[0],
                        z: params[2],
                    }
                    .distance(point)
                        <= 16.0
            }
        })
    }

    pub fn elevation(&self, point: Point) -> f32 {
        unsafe { (self.cb().elevation)(self.id, point.x, point.z) }
    }

    pub fn can_place(&self, def: DefId, site: Site) -> bool {
        site.point.on_map(self.map_size())
            && unsafe {
                (self.cb().can_build)(
                    self.id,
                    def,
                    self.ground(site.point).as_mut_ptr(),
                    site.facing,
                )
            }
    }

    fn ground(&self, point: Point) -> [f32; 3] {
        [point.x, self.elevation(point), point.z]
    }

    pub fn site(&self, def: DefId, origin: Point, radius: f32, clearance: i32) -> Option<Site> {
        (0..4).find_map(|facing| self.site_facing(def, origin, radius, clearance, facing))
    }

    /// Ask Recoil for a buildable position and retain the requested orientation.
    /// The caller still checks future footprints and exit lanes.
    pub fn site_facing(
        &self,
        def: DefId,
        origin: Point,
        radius: f32,
        clearance: i32,
        facing: i32,
    ) -> Option<Site> {
        let mut origin = self.ground(origin);
        let size = self.map_size();
        let mut pos = [-1.0; 3];
        unsafe {
            (self.cb().build_site)(
                self.id,
                def,
                origin.as_mut_ptr(),
                radius,
                clearance,
                facing,
                pos.as_mut_ptr(),
            )
        };
        let point = Point {
            x: pos[0],
            z: pos[2],
        };
        (point.on_map(size)
            && unsafe { (self.cb().can_build)(self.id, def, pos.as_mut_ptr(), facing) })
        .then_some(Site { point, facing })
    }

    /// Pass a C-compatible order to the engine synchronously. Callers pair the
    /// command number with the matching repr(C) payload above. Acceptance alone
    /// does not prove a building was created.
    fn send<T>(&self, topic: i32, data: &mut T) -> bool {
        // -1 addresses the engine and leaves the command tracking ID unset.
        unsafe {
            (self.cb().command)(
                self.id,
                COMMAND_TO_ID_ENGINE,
                -1,
                topic,
                (data as *mut T).cast::<c_void>(),
            ) == 0
        }
    }

    pub fn build(&self, unit: UnitId, def: DefId, site: Option<Site>) -> bool {
        self.queue_build(unit, def, site, false)
    }

    /// Send a building site or a factory production order. Only building queues
    /// use Shift. For a factory the same modifier requests five units.
    pub fn queue_build(&self, unit: UnitId, def: DefId, site: Option<Site>, append: bool) -> bool {
        let mut pos = site.map(|site| self.ground(site.point));
        self.send(
            COMMAND_UNIT_BUILD,
            &mut BuildOrder {
                order: Order::queued(unit, append),
                def,
                pos: pos.as_mut().map_or(null_mut(), |value| value.as_mut_ptr()),
                facing: site.map_or(-1, |value| value.facing),
            },
        )
    }

    /// Fraction of current hit points remaining. Query only units from a
    /// current team or line-of-sight snapshot. An invalid maximum should
    /// never trigger an emergency retreat or an opportunistic attack.
    pub fn health_fraction(&self, unit: UnitId) -> f32 {
        let max = unsafe { (self.cb().max_health)(self.id, unit) };
        if max > 0.0 {
            let current = unsafe { (self.cb().health)(self.id, unit) };
            (current / max).clamp(0.0, 1.0)
        } else {
            1.0
        }
    }

    /// Current hit points, when the engine will tell us.
    pub fn health(&self, unit: UnitId) -> Option<f32> {
        let health = unsafe { (self.cb().health)(self.id, unit) };
        (health > 0.0).then_some(health)
    }

    /// Fraction of construction completed, independent of current hit points.
    pub fn build_progress(&self, unit: UnitId) -> f32 {
        unsafe { (self.cb().build_progress)(self.id, unit) }
    }

    /// Let a stationary construction turret help a factory's current and
    /// future builds. SGuardUnitCommand has the standard header followed
    /// by the guarded unit ID. Mobile builders must use one-shot repairs.
    pub fn assist_factory(&self, tower: Unit, factory: Unit) -> bool {
        if self.speed(tower.def) > 0.0 || !self.is_factory(factory.def) {
            return false;
        }
        self.send(
            COMMAND_UNIT_GUARD,
            &mut TargetOrder {
                order: Order::new(tower.id),
                target: factory.id,
            },
        )
    }

    /// SReclaimFeatureUnitCommand expects the original feature ID. Recoil
    /// applies the unit/feature offset internally when translating the order.
    pub fn reclaim(&self, builder: Unit, feature: i32) -> bool {
        self.send(
            COMMAND_UNIT_RECLAIM_FEATURE,
            &mut TargetOrder {
                order: Order::new(builder.id),
                target: feature,
            },
        )
    }

    /// Request one repair. Recoil releases the builder when this target finishes,
    /// which is important for the commander's first constructor assist.
    pub fn repair(&self, unit: UnitId, target: UnitId) -> bool {
        self.queue_repair(unit, target, false)
    }

    pub fn queue_repair(&self, unit: UnitId, target: UnitId, append: bool) -> bool {
        self.send(
            COMMAND_UNIT_REPAIR,
            &mut TargetOrder {
                order: Order::queued(unit, append),
                target,
            },
        )
    }

    pub fn stop(&self, unit: UnitId) {
        self.send(COMMAND_UNIT_STOP, &mut Order::new(unit));
    }
}
