//! Faction-independent defense motifs, placed relative to a defended site.

use crate::strategy::Point;

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Role {
    Light,
    Heavy,
    Artillery,
    AntiAir,
    Barrier,
    Radar,
}

#[derive(Clone, Copy)]
pub struct Traits {
    /// Suitability against ground units.
    pub ground: f32,
    /// Suitability against aircraft.
    pub air: f32,
    /// Suitability for engaging at distance.
    pub range: f32,
    /// Suitability for a single narrow approach.
    pub choke: f32,
    /// Suitability for multiple paths around the site.
    pub flank: f32,
    /// Overall capacity to handle a substantial attack.
    pub strength: f32,
}

#[derive(Clone, Copy)]
struct Slot {
    role: Role,
    right: f32,
    forward: f32,
    required: bool,
}

#[derive(Clone, Copy, Debug)]
pub struct PlacedSlot {
    pub role: Role,
    pub point: Point,
    /// A copy is useful only if all of its required slots can be placed.
    pub required: bool,
    /// The center is copy zero, followed by the two sides.
    pub copy: usize,
}

pub struct Template {
    pub id: &'static str,
    pub traits: Traits,
    spacing: f32,
    motif: &'static [Slot],
}

impl Template {
    /// Face the motif toward the expected approach. When the frontage is too
    /// broad for one copy, emit a pair of side copies after the center so the
    /// placement planner can stop within its budget or available build area.
    pub fn slots(&self, center: Point, toward: Point, width: f32) -> Vec<PlacedSlot> {
        let distance = center.distance(toward);
        let forward = if distance.is_finite() && distance > 1.0 {
            Point {
                x: (toward.x - center.x) / distance,
                z: (toward.z - center.z) / distance,
            }
        } else {
            Point { x: 0.0, z: 1.0 }
        };
        let right = Point {
            x: forward.z,
            z: -forward.x,
        };
        let offsets = [0.0, -self.spacing, self.spacing];
        let copies = if width > self.spacing { 3 } else { 1 };
        let mut placed = Vec::with_capacity(copies * self.motif.len());
        for (copy, lateral) in offsets[..copies].iter().enumerate() {
            for slot in self.motif {
                placed.push(PlacedSlot {
                    role: slot.role,
                    point: Point {
                        x: center.x + forward.x * slot.forward + right.x * (slot.right + lateral),
                        z: center.z + forward.z * slot.forward + right.z * (slot.right + lateral),
                    },
                    required: slot.required,
                    copy,
                });
            }
        }
        placed
    }
}

use Role::{AntiAir, Artillery, Barrier, Heavy, Light, Radar};

const fn required(role: Role, right: f32, forward: f32) -> Slot {
    Slot {
        role,
        right,
        forward,
        required: true,
    }
}

const fn optional(role: Role, right: f32, forward: f32) -> Slot {
    Slot {
        required: false,
        ..required(role, right, forward)
    }
}

pub const TEMPLATES: &[Template] = &[
    Template {
        id: "watchpost",
        traits: Traits {
            ground: 0.46,
            air: 0.0,
            range: 0.26,
            choke: 0.55,
            flank: 0.35,
            strength: 0.22,
        },
        spacing: 230.0,
        motif: &[required(Light, 0.0, 128.0)],
    },
    Template {
        id: "anti_air_post",
        traits: Traits {
            ground: 0.0,
            air: 0.64,
            range: 0.46,
            choke: 0.2,
            flank: 0.48,
            strength: 0.25,
        },
        spacing: 250.0,
        motif: &[required(AntiAir, 0.0, 96.0)],
    },
    Template {
        id: "radar_guard",
        traits: Traits {
            ground: 0.47,
            air: 0.0,
            range: 0.53,
            choke: 0.36,
            flank: 0.63,
            strength: 0.3,
        },
        spacing: 248.0,
        motif: &[required(Light, 0.0, 144.0), required(Radar, 0.0, -64.0)],
    },
    Template {
        id: "crossfire",
        traits: Traits {
            ground: 0.67,
            air: 0.0,
            range: 0.36,
            choke: 0.68,
            flank: 0.72,
            strength: 0.43,
        },
        spacing: 280.0,
        motif: &[required(Light, -80.0, 144.0), required(Light, 80.0, 144.0)],
    },
    Template {
        id: "air_screen",
        traits: Traits {
            ground: 0.0,
            air: 0.96,
            range: 0.56,
            choke: 0.2,
            flank: 0.8,
            strength: 0.52,
        },
        spacing: 296.0,
        motif: &[
            required(AntiAir, -92.0, 112.0),
            required(AntiAir, 92.0, 96.0),
            optional(Radar, 0.0, -64.0),
        ],
    },
    Template {
        id: "roadblock",
        traits: Traits {
            ground: 0.62,
            air: 0.0,
            range: 0.29,
            choke: 0.97,
            flank: 0.25,
            strength: 0.44,
        },
        spacing: 256.0,
        motif: &[
            required(Light, 0.0, 128.0),
            required(Barrier, -56.0, 184.0),
            required(Barrier, 56.0, 184.0),
        ],
    },
    Template {
        id: "heavy_anchor",
        traits: Traits {
            ground: 0.8,
            air: 0.0,
            range: 0.57,
            choke: 0.88,
            flank: 0.41,
            strength: 0.65,
        },
        spacing: 290.0,
        motif: &[required(Heavy, 0.0, 144.0), optional(Light, 92.0, 112.0)],
    },
    Template {
        id: "ridge_battery",
        traits: Traits {
            ground: 0.69,
            air: 0.0,
            range: 0.95,
            choke: 0.45,
            flank: 0.48,
            strength: 0.62,
        },
        spacing: 300.0,
        motif: &[required(Artillery, 0.0, 96.0), optional(Radar, 0.0, -96.0)],
    },
    Template {
        id: "bastion",
        traits: Traits {
            ground: 0.98,
            air: 0.0,
            range: 0.62,
            choke: 0.94,
            flank: 0.6,
            strength: 0.98,
        },
        spacing: 330.0,
        motif: &[
            required(Heavy, 0.0, 136.0),
            required(Light, -100.0, 120.0),
            required(Light, 100.0, 120.0),
            optional(Barrier, -56.0, 192.0),
            optional(Barrier, 56.0, 192.0),
        ],
    },
    Template {
        id: "combined_screen",
        traits: Traits {
            ground: 0.56,
            air: 0.66,
            range: 0.46,
            choke: 0.47,
            flank: 0.7,
            strength: 0.48,
        },
        spacing: 268.0,
        motif: &[required(Light, -48.0, 144.0), required(AntiAir, 48.0, 76.0)],
    },
    Template {
        id: "covered_battery",
        traits: Traits {
            ground: 0.91,
            air: 0.7,
            range: 0.98,
            choke: 0.72,
            flank: 0.68,
            strength: 0.95,
        },
        spacing: 330.0,
        motif: &[
            required(Artillery, 0.0, 104.0),
            required(Light, -96.0, 160.0),
            required(AntiAir, 96.0, 96.0),
            optional(Radar, 0.0, -80.0),
        ],
    },
    Template {
        id: "perimeter",
        traits: Traits {
            ground: 0.7,
            air: 0.7,
            range: 0.42,
            choke: 0.29,
            flank: 0.99,
            strength: 0.75,
        },
        spacing: 368.0,
        motif: &[
            required(Light, -128.0, 104.0),
            required(Light, 128.0, 104.0),
            required(AntiAir, 0.0, 64.0),
            optional(Radar, 0.0, -112.0),
        ],
    },
];

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::BTreeSet;

    #[test]
    fn published_templates_have_distinct_ids_and_a_required_weapon() {
        let ids: BTreeSet<_> = TEMPLATES.iter().map(|template| template.id).collect();
        assert_eq!(ids.len(), 12);
        for template in TEMPLATES {
            assert!(template.motif.iter().any(|slot| {
                slot.required && matches!(slot.role, Light | Heavy | Artillery | AntiAir)
            }));
            let profile = template.traits;
            assert!(
                [
                    profile.ground,
                    profile.air,
                    profile.range,
                    profile.choke,
                    profile.flank,
                    profile.strength
                ]
                .into_iter()
                .all(|value| (0.0..=1.0).contains(&value))
            );
        }
    }

    #[test]
    fn broad_fronts_add_mirrored_copies_without_replacing_the_center() {
        let template = &TEMPLATES[0];
        let center = Point { x: 600.0, z: 600.0 };
        let enemy = Point { x: 900.0, z: 600.0 };
        let narrow = template.slots(center, enemy, 120.0);
        let broad = template.slots(center, enemy, 520.0);
        assert_eq!(narrow.len(), 1);
        assert_eq!(broad.len(), 3);
        assert_eq!(broad[0].point, Point { x: 728.0, z: 600.0 });
        assert_eq!(broad[0].point, narrow[0].point);
        assert_eq!((broad[0].copy, broad[1].copy, broad[2].copy), (0, 1, 2));
        assert_eq!(broad[1].point.z - center.z, center.z - broad[2].point.z);
        assert!(broad.iter().all(|slot| slot.role == Light && slot.required));
    }
}
