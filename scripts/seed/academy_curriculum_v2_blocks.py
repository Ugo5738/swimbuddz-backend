"""Reusable V2 building blocks for:
1. SwimBuddz Beginner Method (Stages 1-4: Adult Scaffolding + Efficiency Rotation)
2. SwimBuddz Level 1 Coach Certification (Etiquette, Teach-Back Loop, Ops & Practicum)

Appended into ``scripts/seed/academy_curriculum_v2.py`` so every block is seeded
idempotently and can be stacked in any sequence across Student Beginner,
Accelerated, or Level 1 Coach Certification programmes via
``/admin/academy/requirements``.
"""

from decimal import Decimal

BEGINNER_METHOD_DRILLS = [
    {
        "code": "DRL-BEG-POOL-ENTRY-EXIT",
        "title": "Proper Pool Entry & Calm Exit",
        "description": "Repeatable, anxiety-free pool entry and exit mechanics for adult beginners.",
        "primary_focal_cue": "Controlled sit-and-pivot or ladder entry with hands braced; never jump into unknown depth.",
        "steps_json": [
            "Check water depth markings and confirm lifeguard visibility before entering.",
            "Sit on the pool edge, place both hands to one side, pivot belly toward the wall, and slide calmly into chest-deep water.",
            "Practice exiting calmly via ladder and pool edge using both palms and a controlled knee lift.",
        ],
        "safety_json": {
            "min_depth_m": 1.0,
            "max_depth_m": 1.3,
            "notes": "Chest-deep water only; coach positioned pool-side.",
        },
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-MOUTH-NOSE-BREATHING",
        "title": "Rhythmic Mouth-Inhale / Nose-Exhale Breathing",
        "description": "Foundational water breathing: calm mouth inhale above water and steady nasal exhalation underwater.",
        "primary_focal_cue": "Inhale calmly through your mouth above water; exhale smoothly through your nose underwater.",
        "steps_json": [
            "Stand comfortably in chest-deep water holding the pool edge lightly if needed.",
            "Take a relaxed breath in through your mouth above the surface.",
            "Submerge mouth and nose while exhaling steadily through your nose to prevent water entering and release CO2.",
            "Rise smoothly, finish exhaling as your mouth clears, and repeat in a calm rhythm.",
        ],
        "safety_json": {
            "min_depth_m": 1.0,
            "max_depth_m": 1.4,
            "notes": "Allow gentle mouth exhalation too if a beginner feels breathless; never hold breath underwater.",
        },
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-GLIDE",
        "title": "Horizontal Push-Off Glide",
        "description": "Relaxed horizontal push-off letting water support a long, streamlined body line.",
        "primary_focal_cue": "Arms long in front, eyes looking straight down, let momentum carry you.",
        "steps_json": [
            "Place one foot flat against the pool wall in chest-deep water with arms extended forward.",
            "Take a relaxed mouth inhale, lower face into the water, and push gently off the wall.",
            "Exhale steadily through your nose while holding a long, relaxed body line until momentum slows.",
        ],
        "safety_json": {"min_depth_m": 1.0, "max_depth_m": 1.4},
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-STAND-RECOVERY",
        "title": "Recovery to Standing from Horizontal Float",
        "description": "Guaranteed self-rescue from face-down horizontal position back to stable footing on the pool floor.",
        "primary_focal_cue": "Pull knees to chest and sweep hands downward first; lift your head last.",
        "steps_json": [
            "Float face-down in chest-deep water near the wall.",
            "Tuck both knees firmly toward your chest while pressing both palms downward toward your hips.",
            "Extend feet straight down to plant firmly on the pool floor before raising your head to breathe.",
        ],
        "safety_json": {
            "min_depth_m": 1.0,
            "max_depth_m": 1.3,
            "notes": "Teach before unassisted glides; eliminates fear of losing footing.",
        },
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-GLIDE-STAND",
        "title": "Gliding + Recovery to Standing",
        "description": "Combines relaxed push-off gliding with calm, controlled recovery back to standing.",
        "primary_focal_cue": "Glide with steady nose-exhale, then tuck knees and plant feet calmly before lifting head.",
        "steps_json": [
            "Push off the wall into a smooth 3-5m horizontal glide with face down and steady nasal exhale.",
            "Before momentum fully dies, tuck knees to chest and sweep palms down.",
            "Plant both feet firmly on the pool floor and stand up calmly without rushing.",
        ],
        "safety_json": {"min_depth_m": 1.0, "max_depth_m": 1.4},
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-WALL-FLUTTER",
        "title": "Wall-Anchored Hip-Driven Flutter Kick",
        "description": "Learning compact, straight-leg flutter kick mechanics while safely supported on the pool wall.",
        "primary_focal_cue": "Kick from the hips with soft ankles and toes pointed—avoid bicycle knees.",
        "steps_json": [
            "Hold the pool coping with arms extended and float horizontally with eyes down or chin resting comfortably.",
            "Kick continuously from the hips with long, relaxed legs and small surface splash.",
            "Practice 15-20 second sets focusing on smooth tempo rather than forceful knee bends.",
        ],
        "safety_json": {"min_depth_m": 1.0, "max_depth_m": 1.5},
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-BOARD-GLIDE-KICK",
        "title": "Wall Glide + Kickboard Flutter Kick",
        "description": "Using a kickboard scaffold to connect push-off glide with sustained horizontal flutter kick propulsion.",
        "primary_focal_cue": "Push off cleanly, keep arms long on the board, and power forward with compact hip kicks.",
        "steps_json": [
            "Hold the top edges of a kickboard with straight arms and push off the wall.",
            "Submerge face with eyes looking down, exhaling steadily through your nose.",
            "Engage steady hip-driven flutter kicks to travel smoothly across the lane.",
        ],
        "safety_json": {"min_depth_m": 1.1, "max_depth_m": 1.6},
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-VERTICAL-FLUTTER",
        "title": "Vertical Flutter Kick (Propulsion & Treading Bridge)",
        "description": "Upright flutter kick drill that corrects bicycle kicking immediately and transfers to horizontal kick, backstroke, treading, and warm-ups.",
        "primary_focal_cue": "Stay tall and vertical; kick rapidly from the hips so both tops and soles of feet push water.",
        "steps_json": [
            "Move to chest-to-neck-deep water (or deep water near the edge with supervision) and assume a tall vertical posture.",
            "Kick continuously with straight-ish legs and loose ankles to keep chin clear of the water.",
            "Perform 15-30 second intervals with arms sculling gently or crossed over chest as skill improves.",
        ],
        "safety_json": {
            "min_depth_m": 1.4,
            "max_depth_m": 2.2,
            "notes": "Keep beginners within arm's reach of the wall during initial vertical sets.",
        },
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-BOARD-BREATHE-UP",
        "title": "Kickboard Flutter Kick — Head-Up Breath & Return Underwater",
        "description": "Transitional breathing drill combining kickboard flutter kick with timed head lifts to inhale and smooth return underwater.",
        "primary_focal_cue": "Exhale fully underwater, lift smoothly just enough to inhale through mouth, and return eyes straight down.",
        "steps_json": [
            "Glide and flutter kick with face down, holding the kickboard with extended arms.",
            "Exhale steadily through your nose for 3-5 seconds underwater.",
            "Raise chin briefly to inhale calmly through your mouth while maintaining continuous kicking, then return face cleanly underwater.",
        ],
        "safety_json": {
            "min_depth_m": 1.1,
            "max_depth_m": 1.8,
            "notes": "Coach cue: frame forward breath lift as a temporary bridge before Stage 3 side breathing.",
        },
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-BOARD-HEAD-UP",
        "title": "Kickboard Flutter Kick — Head Raised Throughout",
        "description": "Short transitional leg-conditioning and confidence kickboard drill with head held above water throughout.",
        "primary_focal_cue": "Keep steady hip kicks for leg stamina—notice how raising the head lowers hips slightly compared to eyes-down kicking.",
        "steps_json": [
            "Hold the kickboard firmly with arms extended and chin above water.",
            "Flutter kick smoothly across 12.5-25m focusing on rhythm and continuous leg engagement without stopping.",
            "Pair immediately with an eyes-down rep so the learner feels how lowering the head lifts the hips back up.",
        ],
        "safety_json": {
            "min_depth_m": 1.1,
            "max_depth_m": 1.8,
            "notes": "Keep sets short to avoid lower-back/neck tension and always explain the seesaw physics aloud.",
        },
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-QUADRANT-SIDE-BREATH",
        "title": "4-Step Kickboard Quadrant Side-Breathing Drill",
        "description": "Structured 4-step cognitive progression introducing rotational side breathing with kickboard support.",
        "primary_focal_cue": "Step 1 two hands top -> Step 2 top & bottom -> Step 3 turn side with one ear in water -> Step 4 eyes back down.",
        "steps_json": [
            "Step 1: Flutter kick with face in water and BOTH hands on the top quadrants of the kickboard.",
            "Step 2: Keep face in water while sliding the breathing-side hand to the bottom quadrant of the board.",
            "Step 3: Turn head cleanly to the side (aiming one ear in the water, eyes toward the side wall rather than rolling onto the back) to inhale calmly.",
            "Step 4: Turn head smoothly back downward into the water and resume steady nasal exhalation.",
        ],
        "safety_json": {
            "min_depth_m": 1.1,
            "max_depth_m": 1.8,
            "notes": "Require learner verbal teach-back of Steps 1-4 before pushing off the wall.",
        },
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-BOARD-BREATH-PULL",
        "title": "4-Step Side Breathing + Single-Arm Pull & Recovery",
        "description": "Adds the breathing-side arm pull and recovery swing onto Step 4 of the kickboard side-breathing progression.",
        "primary_focal_cue": "Finish your calm side breath, turn eyes back down, then swing the breathing-side arm cleanly through pull and recovery.",
        "steps_json": [
            "Execute Steps 1-3 of the quadrant kickboard side-breathing drill with continuous flutter kick.",
            "On Step 4, pull the breathing-side hand back through the water as your head returns downward.",
            "Swing the arm forward cleanly to recover onto the kickboard top quadrant and reset before the next cycle.",
        ],
        "safety_json": {"min_depth_m": 1.1, "max_depth_m": 1.8},
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-NO-BOARD-TRIAL",
        "title": "Unassisted Freestyle Breathing & Arm Trial (Without Kickboard)",
        "description": "Confidence bridge transitioning from kickboard side breathing + pull into short unassisted swimming.",
        "primary_focal_cue": "Keep the exact same 4-step breathing rhythm over short 5-10m repeats without rushing.",
        "steps_json": [
            "Set the kickboard aside and push off into a short horizontal glide with gentle flutter kick.",
            "Execute 2-3 controlled arm strokes and one calm side breath using the same rhythm practiced on the board.",
            "Recover calmly to standing (or finish at the wall) after 5-10m before building distance gradually.",
        ],
        "safety_json": {
            "min_depth_m": 1.1,
            "max_depth_m": 1.5,
            "notes": "Start in chest-deep water so standing recovery remains immediately available.",
        },
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-SNORKEL-90-ROLL",
        "title": "90-Degree Alternating Body Rotation with Center Snorkel",
        "description": "Core-led 90-degree side-to-side body rotation with arms at sides and head held steady using a center snorkel.",
        "primary_focal_cue": "Keep your head still looking straight down in line with your spine as shoulders and hips rotate cleanly to 90 degrees.",
        "steps_json": [
            "Fit a sanitized center snorkel, push off with both arms resting comfortably by your sides, and flutter kick lightly.",
            "Keep your head completely steady facing downward in a straight spinal line.",
            "Rotate shoulders and hips together onto one side (90 degrees), pause briefly to feel side balance, then alternate cleanly to the opposite side.",
        ],
        "safety_json": {
            "min_depth_m": 1.2,
            "max_depth_m": 2.0,
            "notes": "Sanitize shared snorkels between swimmers; clear tube calmly before starting.",
        },
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-EXTENDED-BROKEN-ARM",
        "title": "Extended Lead-Arm Swap + Broken-Arm Pull to Thigh (Underwater Recovery)",
        "description": "Connects 90-degree body rotation with an extended lead arm, bent-elbow ('broken arm') catch/pull, straight thumb-to-thigh finish, and underwater recovery.",
        "primary_focal_cue": "Hold the lead arm long, pull with a bent 'broken arm' to grab water, and finish straight grazing the thigh with your thumb before recovering underwater.",
        "steps_json": [
            "With center snorkel and 90-degree body rotation, stretch the lead arm straight forward underwater while the trailing arm rests by the hip.",
            "Initiate the pull using a bent-elbow ('broken arm' / early vertical forearm) to catch more water efficiently.",
            "Finish the push straight back past the hip so your thumb lightly grazes your thigh.",
            "Recover the hand forward underwater (without exiting the surface yet) while swapping cleanly into the opposite extended-arm rotation.",
        ],
        "safety_json": {"min_depth_m": 1.2, "max_depth_m": 2.0},
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-HIGH-ELBOW-RECOVERY",
        "title": "Body Rotation with Above-Water High-Elbow Recovery",
        "description": "Upgrades underwater recovery to a relaxed above-water high-elbow recovery while keeping core rotation and broken-arm pull intact.",
        "primary_focal_cue": "Finish past the thigh, then lift a relaxed high elbow so forearm and fingertips hang softly over the water.",
        "steps_json": [
            "Swim with 90-degree body rotation, extended lead arm, and broken-arm pull finishing at the thigh.",
            "Exit the thumb past the hip and lead the above-water recovery with a relaxed high elbow.",
            "Slide fingertips cleanly forward into the extended lead position as your torso rotates onto the opposite side.",
        ],
        "safety_json": {"min_depth_m": 1.2, "max_depth_m": 2.0},
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-SIDE-BALANCE-BOARD",
        "title": "Extended-Arm Side-Balance Breathing with Kickboard",
        "description": "Reinforces long side-lying balance during side breathing by holding a kickboard with the extended lead arm.",
        "primary_focal_cue": "Keep the extended lead arm long and steady on the board while rotating cleanly onto your side to breathe.",
        "steps_json": [
            "Hold the kickboard out in front with one fully extended lead arm while the opposite arm rests at your side.",
            "Flutter kick gently in a balanced side-lying position.",
            "Rotate head smoothly to the side to breathe without pressing down on the board, then return eyes downward.",
        ],
        "safety_json": {"min_depth_m": 1.2, "max_depth_m": 2.0},
        "requires_supervision": True,
    },
    {
        "code": "DRL-BEG-FULL-INTEGRATION",
        "title": "Full Beginner Freestyle Integration (Putting It All Together)",
        "description": "Combines calm breathing, balance, 90-degree body rotation, broken-arm pull, and high-elbow recovery into smooth continuous swimming.",
        "primary_focal_cue": "Pick one focal cue per length—calm exhale, patient lead hand, or relaxed high elbow—never chase speed over ease.",
        "steps_json": [
            "Push off in a streamlined glide and transition smoothly into relaxed flutter kick.",
            "Link extended lead-arm swaps, bent-elbow pull to the thigh, relaxed high-elbow recovery, and calm side breathing.",
            "Complete 15-25m controlled repeats resting cleanly at the wall between lengths before extending to 50m.",
        ],
        "safety_json": {"min_depth_m": 1.2, "max_depth_m": 2.0},
        "requires_supervision": True,
    },
]

COACH_L1_DRILLS = [
    {
        "code": "DRL-COACH-PREPOOL-CHECK",
        "title": "30-Min Pre-Session Deck, Lifeguard & Headcount Routine",
        "description": "Standard SwimBuddz coach readiness ritual ensuring water clarity, lifeguard verification, equipment safety, and active headcounts.",
        "primary_focal_cue": "Arrive 30 minutes early, verify lifeguard and water clarity before anyone enters, and never turn your back on the water.",
        "steps_json": [
            "Arrive 30 minutes prior to session start; inspect water clarity (bottom clearly visible), deck hazards, lane availability, and rescue/first-aid kit.",
            "Confirm on-duty lifeguard presence and emergency hotline access before allowing any learner into the pool.",
            "Run active headcounts at entry, every 10-15 minutes, and at exit; verify roster before starting.",
        ],
        "safety_json": {
            "notes": "Hard safety standard per COACH_HANDBOOK.md Section 8. Never coach solo without lifeguard support unless holding current lifeguard certification.",
        },
        "requires_supervision": True,
    },
    {
        "code": "DRL-COACH-TEACH-BACK-LOOP",
        "title": "5-Step SwimBuddz Drill Delivery Loop (Why -> Show -> Hear Back -> Try -> One-Cue)",
        "description": "Mandatory SwimBuddz adult-coaching loop ensuring learners understand the physics 'why' and repeat back their single focal cue before pushing off.",
        "primary_focal_cue": "Never let a student push off until you have explained the WHY, demoed 1 focal point, and HEARD BACK from the student in their own words.",
        "steps_json": [
            "WHY: Explain the physics or physiology behind the drill in plain, respectful adult language (under 30 seconds).",
            "SHOW: Perform a calm, clean demonstration emphasizing ONE primary focal point only.",
            "HEAR BACK: Ask the student to state back what they are focusing on and confirm comfort before anyone pushes off.",
            "TRY: Observe a short, controlled rep from a clear side angle while keeping eyes on the full group.",
            "ONE-CUE: Give specific observed praise, ONE adjustment only, and ask what the learner felt.",
        ],
        "safety_json": {
            "notes": "Core SwimBuddz pedagogy per ADULT_LEARNING_PRINCIPLES.md and ADR-019.",
        },
        "requires_supervision": True,
    },
    {
        "code": "DRL-COACH-CONSENT-SPOTTING",
        "title": "Empathetic Fear Validation & Verbal Consent Before Physical Spotting",
        "description": "Trauma-informed adult coaching communication eliminating dismissive phrases and requiring explicit verbal consent before hands-on cueing.",
        "primary_focal_cue": "Validate fear scientifically, avoid banned phrases ('just relax'), and ask verbal permission before any physical touch.",
        "steps_json": [
            "Acknowledge tension calmly without dismissing it ('It is normal to feel tight—exhaling slowly helps your body settle').",
            "Before touching an elbow, hip, or shoulder to spot/guide, ask explicitly: 'May I gently guide your elbow so you feel the angle?'",
            "Give adult learners autonomy over rep length or equipment choice within safe depth limits.",
        ],
        "safety_json": {
            "notes": "Strict safeguarding and VOICE_AND_TONE.md standard. Zero personal phone exchanges or private side-coaching.",
        },
        "requires_supervision": True,
    },
    {
        "code": "DRL-COACH-MILESTONE-FILMING",
        "title": "Consented Milestone Video Capture & Camera-Angle Honesty",
        "description": "Capturing clean 10-20s waterline side clips directly for the Media Vault and applying ADR-013 visibility rules when reviewing.",
        "primary_focal_cue": "Ask consent before filming, shoot steady waterline side clips, upload only to SwimBuddz Vault, and never diagnose invisible underwater faults.",
        "steps_json": [
            "Request explicit verbal consent from the learner before recording any clip.",
            "Record a steady 10-20 second waterline side-angle clip focused cleanly on the target milestone.",
            "Upload directly to the SwimBuddz Session Media Vault / milestone claim (never store on personal gallery or forward on WhatsApp).",
            "When reviewing claims, critique only camera-visible mechanics (body line, head carriage, above-water recovery) and write constructive rejection feedback + 1 remedial drill.",
        ],
        "safety_json": {
            "notes": "Enforces ADR-009, ADR-012, and ADR-013 privacy and camera-angle honesty invariants.",
        },
        "requires_supervision": True,
    },
    {
        "code": "DRL-COACH-REGISTER-CLOSEOUT",
        "title": "End-of-Class Student Register Verification & Session Notes",
        "description": "Mandatory post-session close-out marking attendance exceptions before leaving the deck so default-Present reconciliation stays accurate.",
        "primary_focal_cue": "Verify and mark every Absent, Late, or Excused exception BEFORE leaving the pool deck—default-Present means unlogged absences corrupt balances and payouts.",
        "steps_json": [
            "Open the session roster immediately at class end while still on deck.",
            "Mark every Absent, Late, or Excused exception accurately (remember ADR-004 defaults unedited included learners to Present).",
            "Confirm walk-ins/paid_extra participants are properly booked and waivered on-app (ADR-006); never admit off-app walk-ins.",
            "Log 2-3 lines of session notes (drills covered, learner blockers, next-session cue) and pack equipment.",
        ],
        "safety_json": {
            "notes": "Enforces ADR-004, ADR-006, and COACH_HANDBOOK.md Section 10.2.",
        },
        "requires_supervision": True,
    },
    {
        "code": "DRL-COACH-GROUP-LANE-FLOW",
        "title": "4-6 Adult Mixed-Ability Lane Management & Wave Pacing",
        "description": "Managing SwimBuddz's 4-6 learner group ratio smoothly when learners have different fear levels and speeds.",
        "primary_focal_cue": "Stagger short waves, keep anxious learners closest to the shallow wall, and rotate individual cues so nobody stands cold or unseen.",
        "steps_json": [
            "Brief the full 4-6 adult group together on deck using the Why -> Show -> Hear Back loop before splitting into staggered waves.",
            "Position nervous beginners closest to the shallow wall/coach vantage point while faster learners depart first with a clear turn/wait cue.",
            "Deliver 1 concise focal cue per learner per round and keep constant visual sweep across all 4-6 heads.",
        ],
        "safety_json": {
            "notes": "Preserves ADR-010 4-6 learner-per-coach group ratio. Never exceed group safety limits.",
        },
        "requires_supervision": True,
    },
]

BEGINNER_METHOD_MILESTONES = [
    {
        "code": "MS-BEG-S1-COMFORT",
        "title": "Beginner Stage 1: Water Comfort, Entry/Exit & Nose-Exhale Breathing",
        "description": "Demonstrates calm pool entry/exit and rhythmic mouth-inhale above water with steady nasal exhalation underwater.",
        "safety_gate": True,
        "evidence_policy": "video",
        "rubric_json": {
            "goal": "Enter and exit chest-deep water safely and complete 15 calm mouth-inhale / nose-exhale underwater breathing cycles.",
            "criteria": [
                "safe-controlled-entry-and-exit",
                "calm-mouth-inhale-above-water",
                "steady-nose-exhale-underwater",
                "relaxed-no-panic-posture",
            ],
        },
        "assessment_context_json": {
            "pool_depth": "shallow_chest_deep",
            "validity_days": 365,
        },
    },
    {
        "code": "MS-BEG-S2-GLIDE-KICK",
        "title": "Beginner Stage 2: Glide, Stand Recovery & Kickboard/Vertical Flutter Kick",
        "description": "Demonstrates push-off glide with calm standing recovery, hip-driven flutter kick on board, and 15s vertical flutter kick.",
        "safety_gate": False,
        "evidence_policy": "video",
        "rubric_json": {
            "goal": "Execute glide + standing recovery cleanly, kick 15m with kickboard (eyes-down breathing transitions), and sustain 15s vertical flutter kick.",
            "criteria": [
                "smooth-glide-to-stand-recovery",
                "hip-driven-flutter-kick-no-bicycle-knees",
                "fifteen-meter-kickboard-propulsion",
                "vertical-flutter-kick-15s",
            ],
        },
        "assessment_context_json": {
            "pool_depth": "shallow_or_mid",
            "validity_days": 365,
        },
    },
    {
        "code": "MS-BEG-S3-SIDE-BREATH",
        "title": "Beginner Stage 3: 4-Step Side Breathing, Arm Pull & No-Board Trial",
        "description": "Executes the 4-step kickboard quadrant side-breathing progression with arm pull and transitions into a calm unassisted 10m swim trial.",
        "safety_gate": False,
        "evidence_policy": "video",
        "rubric_json": {
            "goal": "Demonstrate Steps 1-4 kickboard side breathing with breathing-side arm pull and swim 10m unassisted without a kickboard.",
            "criteria": [
                "four-step-quadrant-side-breath-clean",
                "ear-in-water-head-alignment",
                "step-4-arm-pull-and-recovery",
                "calm-10m-no-board-trial",
            ],
        },
        "assessment_context_json": {
            "pool_depth": "shallow_or_mid",
            "validity_days": 365,
        },
    },
    {
        "code": "MS-BEG-S4-ROTATION-SWIM",
        "title": "Beginner Stage 4: 90-Degree Body Rotation, High-Elbow Recovery & Continuous Swim",
        "description": "Demonstrates snorkel 90-degree rotation, broken-arm pull finishing at thigh, high-elbow recovery, and continuous 25m integrated freestyle.",
        "safety_gate": False,
        "evidence_policy": "video",
        "rubric_json": {
            "goal": "Demonstrate controlled 90-degree body roll, broken-arm pull to thigh, relaxed high-elbow recovery, and 25m integrated freestyle.",
            "criteria": [
                "steady-head-90-degree-body-roll",
                "broken-arm-catch-and-thigh-graze-finish",
                "relaxed-high-elbow-recovery",
                "continuous-25m-integrated-freestyle",
            ],
        },
        "assessment_context_json": {
            "pool_depth": "standard_25m",
            "validity_days": 365,
        },
    },
]

COACH_L1_MILESTONES = [
    {
        "code": "MS-COACH-L1-GATE1",
        "title": "Coach L1 Mid-Gate (Class 5): Safety, Etiquette & Stages 1-2 Teach-Back",
        "description": "Clears a trainee to shadow and assist the Lead Coach on deck (setup, headcounts, wall spotting, consented filming) without independent supervision.",
        "safety_gate": True,
        "evidence_policy": "observation",
        "rubric_json": {
            "goal": "Pass Safety & Etiquette quiz (100% safety), model 30-min pre-pool routine, and teach one Stage 1-2 drill using Why -> Show -> Hear Back.",
            "criteria": [
                "prepool-safety-and-lifeguard-check-complete",
                "zero-banned-phrases-and-verbal-consent-asked",
                "student-teach-back-verified-before-pushoff",
                "clean-stage-1-and-2-technical-demo",
                "accurate-sandbox-register-and-notes",
            ],
        },
        "assessment_context_json": {
            "context": "supervised_deck_assistant_clearance",
            "validity_days": 365,
        },
    },
    {
        "code": "MS-COACH-L1-GATE2",
        "title": "Coach L1 Ops & Technical Gate (Class 10): Stages 3-4 Demo, Milestone Video & Register Audit",
        "description": "Confirms Stage 3-4 technical demonstration mastery, consented milestone video capture/review with camera-angle honesty, and end-of-class register accuracy.",
        "safety_gate": True,
        "evidence_policy": "video",
        "rubric_json": {
            "goal": "Demonstrate Stages 3-4 cleanly, capture & review consented milestone clips under ADR-013 honesty rules, and pass live end-of-class register audit.",
            "criteria": [
                "clean-stage-3-and-4-demo-and-physics-why",
                "consented-waterline-video-uploaded-to-vault",
                "camera-angle-honest-review-and-remedial-drill",
                "accurate-end-of-class-register-included-vs-paid-extra",
                "external-first-aid-cpr-enrollment-verified",
            ],
        },
        "assessment_context_json": {
            "context": "pre_live_practicum_ops_gate",
            "validity_days": 365,
        },
    },
    {
        "code": "MS-COACH-L1-FINAL",
        "title": "Coach L1 Final Assessment (Class 12): Observed Live Teaching & Grade 1 Sign-Off",
        "description": "Joint Lead Coach + Founder live observed assessment (45-60 min) plus verified external First Aid/CPR certificate authorizing Grade 1 Foundational Coach assignment.",
        "safety_gate": True,
        "evidence_policy": "video",
        "rubric_json": {
            "goal": "Safely deliver an observed 4-6 adult progression using the full SwimBuddz loop, handle safety scenario, reconcile register same-day, and hold valid external First Aid/CPR.",
            "criteria": [
                "continuous-water-vigilance-and-headcounts",
                "consistent-why-show-hear-back-try-one-cue-loop",
                "professional-boundaries-and-empathetic-tone",
                "same-day-register-video-and-notes-audit-passed",
                "valid-external-first-aid-and-cpr-verified",
                "joint-lead-coach-and-founder-signoff",
            ],
        },
        "assessment_context_json": {
            "context": "grade_1_foundational_coach_certification",
            "validity_days": 365,
        },
    },
]

COACH_L1_QUIZZES = [
    {
        "code": "QZ-COACH-ETIQUETTE-SAFETY",
        "title": "SwimBuddz Coach Etiquette, Safeguarding & Golden Safety Rules",
        "description": "100% safety-critical check on pre-session deck protocol, lifeguard rules, verbal consent, anti-poaching boundaries, and SwimBuddz voice.",
        "passing_percent": 100,
        "questions_json": [
            {
                "id": "q1",
                "prompt": "How early must a SwimBuddz coach arrive before a scheduled Academy session to complete water, deck, and lifeguard checks?",
                "options": [
                    "5 minutes before class starts",
                    "30 minutes early",
                    "Right as the first learner walks in",
                ],
                "correct_index": 1,
            },
            {
                "id": "q2",
                "prompt": "An anxious adult learner freezes during their first glide. Which response aligns with SwimBuddz etiquette?",
                "options": [
                    "Tell them 'just relax, it is easy'",
                    "Validate the fear calmly, explain the physics of standing recovery, and ask what small step feels safe",
                    "Compare them to another student who floated on day one",
                ],
                "correct_index": 1,
            },
            {
                "id": "q3",
                "prompt": "A cohort learner asks for your personal WhatsApp number to arrange private weekend make-up lessons. What must you do?",
                "options": [
                    "Share your personal number and collect cash poolside",
                    "Decline private arrangements politely and route all communication and make-ups through SwimBuddz official channels/admin",
                    "Agree privately as long as you tell admin next month",
                ],
                "correct_index": 1,
            },
            {
                "id": "q4",
                "prompt": "When is it acceptable to run a SwimBuddz pool session alone without a lifeguard on duty?",
                "options": [
                    "Whenever the learners are adults",
                    "Never, unless you hold a current accredited lifeguard certification and venue rules permit it",
                    "Only if the pool is under 1.5m deep",
                ],
                "correct_index": 1,
            },
        ],
    },
    {
        "code": "QZ-COACH-PHYSICS-ANDRAGOGY",
        "title": "Adult Learning Physics & the SwimBuddz Teach-Back Gate",
        "description": "Verifies why coaches explain physics first, confirm student teach-back before pushing off, and frame transitional head-up kicking accurately.",
        "passing_percent": 85,
        "questions_json": [
            {
                "id": "q1",
                "prompt": "Before any student pushes off the wall to attempt a drill, what MUST a SwimBuddz coach do?",
                "options": [
                    "Blow a whistle immediately after demonstrating",
                    "Explain the WHY, demonstrate one focal point, and hear back from the student in their own words before they start",
                    "Give five technical corrections at once so they remember everything",
                ],
                "correct_index": 1,
            },
            {
                "id": "q2",
                "prompt": "When using a short head-up kickboard drill with beginners, what physics trade-off must the coach explain aloud?",
                "options": [
                    "Head-up kicking makes hips float higher",
                    "Raising the head drops the hips slightly—it is a brief transitional leg-feel drill, not permanent freestyle head position",
                    "Head position has no effect on hip depth",
                ],
                "correct_index": 1,
            },
            {
                "id": "q3",
                "prompt": "Why does SwimBuddz use a center snorkel during Stage 4 90-degree body rotation drills?",
                "options": [
                    "To make the swimmer swim faster laps",
                    "To remove breathing anxiety so the learner can keep their head steady in line and feel clean core rotation over distance",
                    "To replace side breathing permanently",
                ],
                "correct_index": 1,
            },
        ],
    },
    {
        "code": "QZ-COACH-PLATFORM-OPS",
        "title": "End-of-Class Register (ADR-004), Waivers (ADR-006) & Video Honesty (ADR-013)",
        "description": "Operational compliance check on default-Present attendance exceptions, walk-in waiver gates, Media Vault privacy, and camera-angle honesty.",
        "passing_percent": 90,
        "questions_json": [
            {
                "id": "q1",
                "prompt": "Why is marking Absent/Late/Excused exceptions on the student register at the end of EVERY class mandatory under ADR-004?",
                "options": [
                    "Enrolled learners in included classes default to Present—unlogged absences corrupt class balances, media access, and coach payouts",
                    "Attendance is optional and only used at graduation",
                    "The worker marks everyone Absent automatically",
                ],
                "correct_index": 0,
            },
            {
                "id": "q2",
                "prompt": "When reviewing an above-water side-on milestone clip under ADR-013, which diagnosis is FORBIDDEN?",
                "options": [
                    "Observing whether the head is neutral or lifted",
                    "Claiming midline hand crossover or underwater catch faults that are invisible from an above-water side camera",
                    "Prescribing one focal point for visible recovery arm tension",
                ],
                "correct_index": 1,
            },
            {
                "id": "q3",
                "prompt": "What must a coach always include when rejecting a learner's milestone claim (ADR-009)?",
                "options": [
                    "Just click reject with no message to save time",
                    "Mandatory specific constructive feedback on what was observed plus next practice steps / remedial drill",
                    "Send a private voice note from a personal phone number",
                ],
                "correct_index": 1,
            },
        ],
    },
]

BEGINNER_METHOD_LESSONS = [
    {
        "code": "LSN-BEG-S1-COMFORT",
        "title": "Beginner Stage 1: Comfort with the Water",
        "description": "Safe pool entry/exit and calm mouth-inhale / nose-exhale breathing foundations.",
        "duration_minutes": 60,
        "blocks_json": [
            {
                "duration_minutes": 10,
                "activity": "Deck safety brief, depth check & adult fear validation",
            },
            {
                "duration_minutes": 20,
                "activity": "Controlled pool entry & exit practice",
            },
            {
                "duration_minutes": 25,
                "activity": "Mouth-inhale above water / nose-exhale underwater rhythm",
            },
            {
                "duration_minutes": 5,
                "activity": "Calm debrief, register close-out & next-class preview",
            },
        ],
        "safety_json": {"max_ratio": "6:1", "depth": "shallow_chest_deep"},
        "drills": [
            ("DRL-BEG-POOL-ENTRY-EXIT", 0, 3, None),
            ("DRL-BEG-MOUTH-NOSE-BREATHING", 1, 3, None),
        ],
    },
    {
        "code": "LSN-BEG-S2A-GLIDE-WALL",
        "title": "Beginner Stage 2A: Gliding, Standing Recovery & Wall Flutter Kick",
        "description": "Horizontal gliding paired immediately with standing recovery and wall-supported hip flutter kick.",
        "duration_minutes": 60,
        "blocks_json": [
            {"duration_minutes": 10, "activity": "Stage 1 breathing warmup"},
            {
                "duration_minutes": 20,
                "activity": "Gliding & recovery to standing progression",
            },
            {
                "duration_minutes": 20,
                "activity": "Wall-anchored hip-driven flutter kick",
            },
            {
                "duration_minutes": 10,
                "activity": "Guided checks, consent clip & register close-out",
            },
        ],
        "safety_json": {"max_ratio": "6:1", "depth": "shallow_chest_deep"},
        "drills": [
            ("DRL-BEG-GLIDE", 0, 3, Decimal("5.0")),
            ("DRL-BEG-STAND-RECOVERY", 1, 4, None),
            ("DRL-BEG-GLIDE-STAND", 2, 4, Decimal("5.0")),
            ("DRL-BEG-WALL-FLUTTER", 3, 4, None),
        ],
    },
    {
        "code": "LSN-BEG-S2B-BOARD-VERTICAL",
        "title": "Beginner Stage 2B: Kickboard Propulsion, Vertical Kick & Transitional Breathing",
        "description": "Wall glide + kickboard flutter kick, vertical flutter kick mastery, and transitional kickboard breathing drills.",
        "duration_minutes": 60,
        "blocks_json": [
            {
                "duration_minutes": 10,
                "activity": "Glide + standing recovery & vertical flutter kick warmup",
            },
            {
                "duration_minutes": 20,
                "activity": "Wall glide + kickboard flutter kick distance sets",
            },
            {
                "duration_minutes": 20,
                "activity": "Kickboard breathe-up/face-down & brief head-up leg sets (with physics cue)",
            },
            {
                "duration_minutes": 10,
                "activity": "Vertical kick assessment & register close-out",
            },
        ],
        "safety_json": {"max_ratio": "6:1", "depth": "shallow_or_mid"},
        "drills": [
            ("DRL-BEG-BOARD-GLIDE-KICK", 0, 4, Decimal("12.5")),
            ("DRL-BEG-VERTICAL-FLUTTER", 1, 3, None),
            ("DRL-BEG-BOARD-BREATHE-UP", 2, 4, Decimal("12.5")),
            ("DRL-BEG-BOARD-HEAD-UP", 3, 2, Decimal("12.5")),
        ],
    },
    {
        "code": "LSN-BEG-S3A-QUADRANT-BREATH",
        "title": "Beginner Stage 3A: Head Rotation — 4-Step Kickboard Side Breathing",
        "description": "Step-by-step kickboard quadrant side-breathing progression establishing clean head rotation without rolling onto the back.",
        "duration_minutes": 60,
        "blocks_json": [
            {
                "duration_minutes": 10,
                "activity": "Vertical flutter kick & board kick warmup",
            },
            {
                "duration_minutes": 15,
                "activity": "Deck walkthrough & verbal teach-back of Steps 1-4",
            },
            {
                "duration_minutes": 30,
                "activity": "4-step quadrant kickboard side-breathing repeats",
            },
            {"duration_minutes": 5, "activity": "Feedback cues & register close-out"},
        ],
        "safety_json": {"max_ratio": "6:1", "depth": "shallow_or_mid"},
        "drills": [
            ("DRL-BEG-QUADRANT-SIDE-BREATH", 0, 6, Decimal("12.5")),
        ],
    },
    {
        "code": "LSN-BEG-S3B-PULL-NO-BOARD",
        "title": "Beginner Stage 3B: Single-Arm Pull & Transition Off Kickboard",
        "description": "Adds Step 4 breathing-side arm pull and recovery on the board, then transitions smoothly into short unassisted trials.",
        "duration_minutes": 60,
        "blocks_json": [
            {
                "duration_minutes": 10,
                "activity": "4-step quadrant side-breathing recap",
            },
            {
                "duration_minutes": 20,
                "activity": "Step 4 breathing-side arm pull & recovery on board",
            },
            {
                "duration_minutes": 25,
                "activity": "Unassisted 5-10m no-board swim trials",
            },
            {
                "duration_minutes": 5,
                "activity": "Milestone video capture & register close-out",
            },
        ],
        "safety_json": {"max_ratio": "6:1", "depth": "shallow_or_mid"},
        "drills": [
            ("DRL-BEG-BOARD-BREATH-PULL", 0, 4, Decimal("12.5")),
            ("DRL-BEG-NO-BOARD-TRIAL", 1, 4, Decimal("10.0")),
        ],
    },
    {
        "code": "LSN-BEG-S4A-SNORKEL-ROTATION",
        "title": "Beginner Stage 4A: 90-Degree Body Rotation (Snorkel) & Broken-Arm Pull",
        "description": "Core-led 90-degree alternating rotation with a center snorkel followed by extended lead-arm swap and broken-arm pull finishing at the thigh.",
        "duration_minutes": 75,
        "blocks_json": [
            {
                "duration_minutes": 10,
                "activity": "Snorkel hygiene, clearing check & flutter warmup",
            },
            {
                "duration_minutes": 25,
                "activity": "Hands-by-side 90-degree alternating body rotation with snorkel",
            },
            {
                "duration_minutes": 30,
                "activity": "Extended lead-arm swap + broken-arm pull to thigh (underwater recovery)",
            },
            {
                "duration_minutes": 10,
                "activity": "Proprioception debrief & register close-out",
            },
        ],
        "safety_json": {"max_ratio": "6:1", "depth": "mid_or_deep"},
        "drills": [
            ("DRL-BEG-SNORKEL-90-ROLL", 0, 4, Decimal("25.0")),
            ("DRL-BEG-EXTENDED-BROKEN-ARM", 1, 4, Decimal("25.0")),
        ],
    },
    {
        "code": "LSN-BEG-S4B-HIGH-ELBOW-FULL",
        "title": "Beginner Stage 4B: High-Elbow Recovery, Side Balance & Putting It All Together",
        "description": "Introduces relaxed above-water high-elbow recovery, extended-arm kickboard side balance, and full 25m-50m freestyle integration.",
        "duration_minutes": 75,
        "blocks_json": [
            {
                "duration_minutes": 10,
                "activity": "Snorkel rotation & broken-arm pull warmup",
            },
            {
                "duration_minutes": 20,
                "activity": "Above-water high-elbow recovery progression",
            },
            {
                "duration_minutes": 15,
                "activity": "Extended-arm side-balance breathing with kickboard",
            },
            {
                "duration_minutes": 25,
                "activity": "Full freestyle integration repeats & milestone filming",
            },
            {
                "duration_minutes": 5,
                "activity": "Debrief, remedial drill cues & register close-out",
            },
        ],
        "safety_json": {"max_ratio": "6:1", "depth": "standard_25m"},
        "drills": [
            ("DRL-BEG-HIGH-ELBOW-RECOVERY", 0, 4, Decimal("25.0")),
            ("DRL-BEG-SIDE-BALANCE-BOARD", 1, 4, Decimal("12.5")),
            ("DRL-BEG-FULL-INTEGRATION", 2, 4, Decimal("25.0")),
        ],
    },
]

COACH_L1_LESSONS = [
    {
        "code": "LSN-COACH-01-DNA-SAFETY",
        "title": "Coach L1 Class 1: SwimBuddz DNA, Etiquette, Boundaries & Safety",
        "description": "Mission, Trinity model, Empathetic Expert voice, safeguarding boundaries, 30-min pre-pool routine, and Attendance default awareness.",
        "duration_minutes": 120,
        "blocks_json": [
            {
                "duration_minutes": 30,
                "activity": "Deck theory: mission, VOICE_AND_TONE, boundaries, Golden Safety Rules",
            },
            {
                "duration_minutes": 75,
                "activity": "Trainee swim readiness check + Lead Coach models full 30-min deck routine",
            },
            {
                "duration_minutes": 15,
                "activity": "Coach Dashboard walkthrough, ADR-004 register briefing & Quiz Q1",
            },
        ],
        "safety_json": {"max_ratio": "5:1", "depth": "standard_25m"},
        "drills": [
            ("DRL-COACH-PREPOOL-CHECK", 0, 1, None),
            ("DRL-COACH-REGISTER-CLOSEOUT", 1, 1, None),
        ],
    },
    {
        "code": "LSN-COACH-02-FEAR-TEACHBACK",
        "title": "Coach L1 Class 2: Adult Fear Psychology & the Why -> Show -> Hear Back Loop",
        "description": "Neurological adult water fear, verbal consent before physical spotting, and mastering the mandatory 5-step drill delivery loop.",
        "duration_minutes": 120,
        "blocks_json": [
            {
                "duration_minutes": 30,
                "activity": "Deck theory: adult fear validation, banned phrases & 5-step delivery loop",
            },
            {
                "duration_minutes": 75,
                "activity": "Shallow-water roleplay coaching anxious adults with mandatory teach-back gate",
            },
            {
                "duration_minutes": 15,
                "activity": "Sandbox end-of-class register exception drill & 2-line session notes",
            },
        ],
        "safety_json": {"max_ratio": "5:1", "depth": "shallow_chest_deep"},
        "drills": [
            ("DRL-COACH-CONSENT-SPOTTING", 0, 2, None),
            ("DRL-COACH-TEACH-BACK-LOOP", 1, 3, None),
            ("DRL-COACH-REGISTER-CLOSEOUT", 2, 1, None),
        ],
    },
    {
        "code": "LSN-COACH-10-VIDEO-APP-OPS",
        "title": "Coach L1 Class 10: Milestone Videos, Visual Honesty & Platform Operations",
        "description": "Consented waterline filming, Media Vault uploads, ADR-013 camera-angle honesty, mandatory rejection feedback, and full register audit.",
        "duration_minutes": 120,
        "blocks_json": [
            {
                "duration_minutes": 30,
                "activity": "ADR-013 visibility rules, ADR-012 consent/Vault privacy & ADR-009 feedback rules",
            },
            {
                "duration_minutes": 75,
                "activity": "Practical filming lab: record waterline clips, upload, review 3 sample clips & assign 1 remedial drill",
            },
            {
                "duration_minutes": 15,
                "activity": "Live App Ops Audit (included vs paid_extra register, walk-in waivers, CPR check)",
            },
        ],
        "safety_json": {"max_ratio": "5:1", "depth": "standard_25m"},
        "drills": [
            ("DRL-COACH-MILESTONE-FILMING", 0, 3, None),
            ("DRL-COACH-REGISTER-CLOSEOUT", 1, 1, None),
        ],
    },
    {
        "code": "LSN-COACH-11-GROUP-PRACTICUM",
        "title": "Coach L1 Class 11: 4-6 Adult Group Management & Supervised Live Practicum",
        "description": "Managing mixed speeds/anxiety in a 4-6 learner group, handling plateaus/panic/policy questions, and delivering a 25-30 min live segment.",
        "duration_minutes": 120,
        "blocks_json": [
            {
                "duration_minutes": 30,
                "activity": "Lane flow, 4-6 ratio pacing, edge-case scenarios & make-up policy routing",
            },
            {
                "duration_minutes": 75,
                "activity": "Supervised live micro-teaching (25-30 min per trainee on Intro-to-Water / practice group)",
            },
            {
                "duration_minutes": 15,
                "activity": "Real-session close-out (register, consented clip, notes) + 1-on-1 pre-exam debrief",
            },
        ],
        "safety_json": {"max_ratio": "5:1", "depth": "shallow_or_mid"},
        "drills": [
            ("DRL-COACH-GROUP-LANE-FLOW", 0, 2, None),
            ("DRL-COACH-TEACH-BACK-LOOP", 1, 2, None),
            ("DRL-COACH-REGISTER-CLOSEOUT", 2, 1, None),
        ],
    },
    {
        "code": "LSN-COACH-12-FINAL-EXAM",
        "title": "Coach L1 Class 12: Final Observed Live Teaching Exam & Grade 1 Sign-Off",
        "description": "Full 45-60 min observed teaching exam, safety/safeguarding defense, same-day app audit, and joint Lead Coach + Founder certification decision.",
        "duration_minutes": 120,
        "blocks_json": [
            {
                "duration_minutes": 25,
                "activity": "Safety, safeguarding & emergency escalation scenario defense",
            },
            {
                "duration_minutes": 75,
                "activity": "Observed live teaching exam (pre-pool check -> Why/Show/Hear-Back -> safety -> video clip)",
            },
            {
                "duration_minutes": 20,
                "activity": "Same-day register/milestone/notes audit, CPR verification & joint Pass/Defer board",
            },
        ],
        "safety_json": {"max_ratio": "4:1", "depth": "standard_25m"},
        "drills": [
            ("DRL-COACH-PREPOOL-CHECK", 0, 1, None),
            ("DRL-COACH-TEACH-BACK-LOOP", 1, 1, None),
            ("DRL-COACH-MILESTONE-FILMING", 2, 1, None),
            ("DRL-COACH-REGISTER-CLOSEOUT", 3, 1, None),
        ],
    },
]

BEGINNER_METHOD_MODULES = [
    {
        "code": "MOD-BEG-S1-COMFORT",
        "title": "Beginner Stage 1: Comfort with the Water",
        "description": "Adult-first shallow-water orientation covering safe entry/exit and rhythmic mouth-inhale / nose-exhale breathing.",
        "outcomes_json": [
            "Enter and exit the pool safely and calmly without anxiety",
            "Breathe rhythmically: mouth inhale above water, steady nose exhale underwater",
        ],
        "completion_policy_json": {
            "all_required_milestones": True,
            "all_required_quizzes": True,
        },
        "lessons": ["LSN-BEG-S1-COMFORT"],
        "milestones": [("MS-BEG-S1-COMFORT", True, 0)],
        "quizzes": [("QZ-F1-SAFETY", True)],
    },
    {
        "code": "MOD-BEG-S2-MOVEMENT",
        "title": "Beginner Stage 2: Movement, Gliding & Flutter Kick",
        "description": "Gliding + standing recovery, wall flutter kick, kickboard glide/kick, vertical flutter kick, and transitional kickboard breathing.",
        "outcomes_json": [
            "Glide horizontally and recover calmly to standing on demand",
            "Power across the pool with hip-driven kickboard flutter kick and sustain vertical flutter kick",
        ],
        "completion_policy_json": {"all_required_milestones": True},
        "lessons": ["LSN-BEG-S2A-GLIDE-WALL", "LSN-BEG-S2B-BOARD-VERTICAL"],
        "milestones": [("MS-BEG-S2-GLIDE-KICK", True, 0)],
        "quizzes": [("QZ-F2-BREATHING", False)],
    },
    {
        "code": "MOD-BEG-S3-HEAD-ROTATION",
        "title": "Beginner Stage 3: Head Rotation & Side Breathing",
        "description": "Structured 4-step kickboard quadrant side breathing, breathing-side arm pull + recovery, and unassisted no-board swim trials.",
        "outcomes_json": [
            "Execute the 4-step kickboard quadrant side-breathing progression cleanly",
            "Combine Step 4 arm pull + recovery and complete a calm unassisted trial without a kickboard",
        ],
        "completion_policy_json": {"all_required_milestones": True},
        "lessons": ["LSN-BEG-S3A-QUADRANT-BREATH", "LSN-BEG-S3B-PULL-NO-BOARD"],
        "milestones": [("MS-BEG-S3-SIDE-BREATH", True, 0)],
        "quizzes": [],
    },
    {
        "code": "MOD-BEG-S4-BODY-ROTATION",
        "title": "Beginner Stage 4: Body Rotation, Pull & Full Integration",
        "description": "Center-snorkel 90-degree alternating rotation, extended lead-arm swap with broken-arm pull to thigh, high-elbow recovery, side-balance board, and full swim.",
        "outcomes_json": [
            "Rotate cleanly to 90 degrees with a steady head using a center snorkel",
            "Link broken-arm pull finishing at the thigh with relaxed high-elbow recovery into continuous freestyle",
        ],
        "completion_policy_json": {
            "all_required_milestones": True,
            "all_required_quizzes": True,
        },
        "lessons": ["LSN-BEG-S4A-SNORKEL-ROTATION", "LSN-BEG-S4B-HIGH-ELBOW-FULL"],
        "milestones": [("MS-BEG-S4-ROTATION-SWIM", True, 0)],
        "quizzes": [("QZ-F4-DRAG", True)],
    },
]

COACH_L1_MODULES = [
    {
        "code": "MOD-COACH-L1-FOUNDATIONS",
        "title": "Coach L1 Block 1: SwimBuddz Etiquette, Safety & Teach-Back Loop",
        "description": "Clones SwimBuddz culture, safeguarding boundaries, adult fear psychology, pre-session safety routine, and the mandatory Why -> Show -> Hear Back loop. Stack alongside MOD-BEG-S1 and MOD-BEG-S2 to reach the Class 5 Assistant Gate.",
        "outcomes_json": [
            "Execute the 30-min pre-session deck, water, lifeguard, and headcount checklist flawlessly",
            "Teach every drill using Why -> Show -> Hear Back -> Try -> One-Cue with verbal consent before spotting",
            "Clear Mid-Program Assistant Gate (Class 5) for supervised deck assisting",
        ],
        "completion_policy_json": {
            "all_required_milestones": True,
            "all_required_quizzes": True,
        },
        "lessons": ["LSN-COACH-01-DNA-SAFETY", "LSN-COACH-02-FEAR-TEACHBACK"],
        "milestones": [("MS-COACH-L1-GATE1", True, 0)],
        "quizzes": [
            ("QZ-COACH-ETIQUETTE-SAFETY", True),
            ("QZ-COACH-PHYSICS-ANDRAGOGY", True),
        ],
    },
    {
        "code": "MOD-COACH-L1-OPS-VIDEO",
        "title": "Coach L1 Block 2: Milestone Videos, Visual Honesty & Register Ops",
        "description": "Consented waterline milestone filming, Media Vault uploads, ADR-013 camera-angle honesty, mandatory rejection feedback, and end-of-class register reconciliation (ADR-004). Stack after MOD-BEG-S3 and MOD-BEG-S4.",
        "outcomes_json": [
            "Capture clean consented waterline milestone clips and upload strictly to SwimBuddz Vault",
            "Review milestone claims honestly under ADR-013 with constructive rejection feedback and 1 remedial drill",
            "Reconcile end-of-class student attendance registers with 100% accuracy before leaving deck",
        ],
        "completion_policy_json": {
            "all_required_milestones": True,
            "all_required_quizzes": True,
        },
        "lessons": ["LSN-COACH-10-VIDEO-APP-OPS"],
        "milestones": [("MS-COACH-L1-GATE2", True, 0)],
        "quizzes": [("QZ-COACH-PLATFORM-OPS", True)],
    },
    {
        "code": "MOD-COACH-L1-PRACTICUM",
        "title": "Coach L1 Block 3: 4-6 Adult Group Delivery & Final Grade 1 Exam",
        "description": "Managing mixed-ability 4-6 adult groups, supervised live micro-teaching, safety scenario defense, and joint Lead Coach + Founder Grade 1 Certification exam.",
        "outcomes_json": [
            "Lead a safe, structured 4-6 adult SwimBuddz class progression from pre-pool check to register close-out",
            "Pass joint Lead Coach + Founder live observed assessment with verified external First Aid/CPR certification",
        ],
        "completion_policy_json": {"all_required_milestones": True},
        "lessons": ["LSN-COACH-11-GROUP-PRACTICUM", "LSN-COACH-12-FINAL-EXAM"],
        "milestones": [("MS-COACH-L1-FINAL", True, 0)],
        "quizzes": [],
    },
]

EXTENDED_REMEDIAL_DRILLS = [
    (
        "MS-BEG-S1-COMFORT",
        "DRL-BEG-POOL-ENTRY-EXIT",
        0,
        "Repeat calm sit-and-pivot entries until entering feels completely predictable.",
    ),
    (
        "MS-BEG-S1-COMFORT",
        "DRL-BEG-MOUTH-NOSE-BREATHING",
        1,
        "Focus on steady nose exhalation underwater so you never feel water entering your nose.",
    ),
    (
        "MS-BEG-S2-GLIDE-KICK",
        "DRL-BEG-GLIDE-STAND",
        0,
        "Always tuck knees to chest before lifting your head so standing recovery feels effortless.",
    ),
    (
        "MS-BEG-S2-GLIDE-KICK",
        "DRL-BEG-VERTICAL-FLUTTER",
        1,
        "Use short 15s vertical flutter sets to eliminate bicycle knees immediately.",
    ),
    (
        "MS-BEG-S3-SIDE-BREATH",
        "DRL-BEG-QUADRANT-SIDE-BREATH",
        0,
        "Rehearse Steps 1-4 aloud before pushing off and keep one ear resting in the water on Step 3.",
    ),
    (
        "MS-BEG-S3-SIDE-BREATH",
        "DRL-BEG-BOARD-BREATH-PULL",
        1,
        "Keep the non-breathing hand steady on the top quadrant while the breathing-side hand pulls and recovers.",
    ),
    (
        "MS-BEG-S4-ROTATION-SWIM",
        "DRL-BEG-SNORKEL-90-ROLL",
        0,
        "Keep your eyes locked straight down with the snorkel while rotating shoulders and hips cleanly to 90 degrees.",
    ),
    (
        "MS-BEG-S4-ROTATION-SWIM",
        "DRL-BEG-EXTENDED-BROKEN-ARM",
        1,
        "Bend the elbow to catch water cleanly and graze your thigh with your thumb before recovering.",
    ),
    (
        "MS-BEG-S4-ROTATION-SWIM",
        "DRL-BEG-SIDE-BALANCE-BOARD",
        2,
        "Practice side-balance breathing with the extended arm on the board whenever hips drop during breaths.",
    ),
    (
        "MS-COACH-L1-GATE1",
        "DRL-COACH-TEACH-BACK-LOOP",
        0,
        "Slow down before every rep—require the learner to state their single focal cue back to you before pushing off.",
    ),
    (
        "MS-COACH-L1-GATE1",
        "DRL-COACH-PREPOOL-CHECK",
        1,
        "Run the complete 30-min deck, water clarity, and lifeguard checklist out loud before class.",
    ),
    (
        "MS-COACH-L1-GATE2",
        "DRL-COACH-MILESTONE-FILMING",
        0,
        "Ask consent first, hold the camera steady at waterline side angle for 10-20s, and diagnose only visible aspects.",
    ),
    (
        "MS-COACH-L1-GATE2",
        "DRL-COACH-REGISTER-CLOSEOUT",
        1,
        "Make marking Absent/Late/Excused exceptions an automatic habit before walking off deck.",
    ),
    (
        "MS-COACH-L1-FINAL",
        "DRL-COACH-GROUP-LANE-FLOW",
        0,
        "Stagger wave departures cleanly and keep anxious beginners closest to the shallow wall.",
    ),
    (
        "MS-COACH-L1-FINAL",
        "DRL-COACH-TEACH-BACK-LOOP",
        1,
        "Maintain the Why -> Show -> Hear Back -> Try -> One-Cue standard even under exam time pressure.",
    ),
]
