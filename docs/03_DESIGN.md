<div dir="rtl">

# תכנון

## תכנון ברמה גבוהה

- **הסימולטור** (Python, במחשב, רק הספרייה הסטנדרטית) מחזיק את העולם: מעליות, דלתות, נוסעים וזמן. הוא רץ בלי מסך ומקליט את הריצה.
- **המקצה** (C) עונה לכל בקשה על שאלה אחת: איזו מעלית? הוא מחזיק מודל משלו של המעליות. אותו קוד מקור נבנה פעמיים: כמחליף (`stand-in`) במחשב, וכקושחה ללוח ESP32.
- **התאום** (`twin`) הוא אותו מקצה, כתוב שוב ב-Python. הוא עונה בדיוק אותן שורות. קוד ה-C נבדק מולו, והוא עונה במקומו במחשב שאין בו מהדר של C.
- הצדדים מדברים רק בהודעות: הודעת JSON אחת בכל שורה. אותן שורות עוברות ב-TCP במחשב, ובכבל USB או ב-Wi-Fi אל הלוח. גוף ההודעה הוא לפי החוזה. יש עוד חמש הודעות משלנו, והן לא חובה, ועוד שתיים שרק הלוח עונה עליהן. הסימולטור לא יודע מי עונה לו.
- **דף הצפייה** הוא קובץ אחד: הדף, הגופנים וההקלטות בתוכו, בלי שרת ובלי רשת. הוא מנגן הקלטה (`recording`) של ריצה שהסתיימה, ואף פעם לא מריץ את הסימולטור. עותק שלו, הדף המוקלט (`recorded page`), שמור במאגר.
- בהדגמה במחשב עונה המחליף, אם מהדר שכבר יש במחשב בנה אותו והוא עונה על רצפי ההודעות השמורים בדיוק כמו התאום. אחרת עונה התאום. הדף כותב מי ענה ולמה.

</div>

```mermaid
flowchart LR
    CFG["config.json (class contract)"] --> GEN["Request generator"]
    SCN["scenario.json (our settings)"] --> GEN
    CFG --> SIM["Simulator, Python, on the PC"]
    SCN --> SIM
    GEN -->|"requests.csv"| SIM
    SIM -->|"output.csv, stops.csv, retries.csv"| RES["Results table"]
    SIM -->|"recording.json"| WEB["demo.html, one self-contained page, replay only"]
    WEB -->|"a copy kept in the repo"| REC["docs/demo/index.html, the recorded page"]
    SIM <-->|"one JSON line each way"| ALLOC["Allocator: one line in, one line out"]
    ALLOC --- PCS["C core as PC stand-in, TCP on 127.0.0.1"]
    ALLOC --- ESP["C core as ESP32 firmware, USB cable or Wi-Fi"]
    ALLOC --- TWN["Python twin, test oracle and fallback"]
```

<div dir="rtl">

## המודולים

| קובץ או תיקייה | שפה | תפקיד |
|---|---|---|
| `sim/motion.py` | Python | `Leg`: קטע נסיעה בנוסחה: מיקום, מהירות וזמן סיום |
| `sim/model.py` | Python | הרשומות: `SimConfig`, `Building`, `ElevatorModel`, `Request`, `StateReport`, `OutputRow`, `Trip` |
| `sim/contract_io.py` | Python | מתאם החוזה: הקוד היחיד ב-Python שמכיר את מבנה החוזה |
| `sim/elevator_machine.py` | Python | `ElevatorMachine`: כללי העולם למעלית אחת |
| `sim/engine.py` | Python | העולם: לולאת האירועים, דיווחי מצב, פניות למקצה, בקשות חוזרות |
| `sim/recording.py` | Python | `Recording`, `Snapshot`, וקובצי הפלט |
| `sim/link.py` | Python | `Transport` וארבעה סוגים שלו, `WireAllocator`, הפעלת התהליך של המקצה, יומן השורות, וניגון חוזר של יומן שמור |
| `sim/scenario.py` | Python | `Scenario`: קובץ התרחיש שלנו והסכמה שלו, וסט ההשוואה |
| `sim/generator.py` | Python | מחולל הבקשות: פרופיל תנועה נכנס, `requests.csv` יוצא |
| `sim/metrics.py` | Python | מדדים וטבלת ההשוואה |
| `sim/page.py` | Python | `make_page`: בונה את דף הצפייה מ-`web/` ומההקלטות |
| `sim/__main__.py` | Python | שורת הפקודה היחידה, מאחורי כל קובצי ההפעלה |
| `allocator/core/alloc_limits.h`, `alloc.h` | C | הגבולות, והממשק הציבורי של המקצה |
| `allocator/core/json_reader.c` | C | קורא JSON קטן וקפדני, רק להודעות שלנו |
| `allocator/core/line_reader.c` | C | בתים נכנסים, שורות שלמות יוצאות. משותף למחליף ולקושחה |
| `allocator/core/machine.c` | C | אותם כללים כמו `sim/elevator_machine.py`: אותם שמות, אותו סדר |
| `allocator/core/model.c` | C | המודל של המקצה: דיווחי מצב ויציאה |
| `allocator/core/methods.c` | C | שתי השיטות, ו-`explain` |
| `allocator/core/protocol.c` | C | הקוד היחיד ב-C שמכיר את מבנה החוזה: שורה נכנסת, שורה יוצאת |
| `allocator/host/standin.c` | C | המחליף: TCP בכתובת `127.0.0.1`, או קלט ופלט רגיל |
| `allocator/host/echo_server.c` | C | שרת ההד של M0, לבדיקת הכלים |
| `allocator/twin/` | Python | התאום: `state.py`, `model.py`, `methods.py`, `protocol.py`, ו-`__main__.py` שעונה ב-TCP או בקלט ופלט רגיל |
| `allocator/esp32/` | ליבת Arduino דרך PlatformIO | הקושחה: עטיפה דקה ללוח, עד 200 שורות. אותן שורות בכבל ה-USB וב-Wi-Fi, ועוד ההודעות `wifi` ו-`board`. נבנית רק ב-CI |
| `tools/flash_board.py` | Python | מאחורי `Flash Board.bat`: מוצא את הלוח, מוריד את הקושחה של השבב, בודק גיבוב, צורב, ושולח את פרטי ה-Wi-Fi |
| `tools/riscv_check.py` | Python | ליבת ה-C על מעבד RISC-V של 32 סיביות באמולטור, מול המחליף במחשב |
| `web/` | JavaScript | תבנית הדף, `app.js`, `style.css`, `texts.json` (עברית ואנגלית) וגופנים. רק מצייר |
| `docs/demo/index.html` | | הדף המוקלט |
| `scenarios/`, `tests/`, `tools/` | | תרחישים, בדיקות וכלים. ב-`tests/vectors/`: רצפי הודעות שמורים ושורות פגומות |

## חוקי הפרדה

- רק שני קבצים מכירים את מבנה החוזה: `sim/contract_io.py` ו-`allocator/core/protocol.c`. בתאום, רק `allocator/twin/protocol.py` נוגע בהודעות, והוא קורא אותן דרך `contract_io`. אם הכיתה משנה את החוזה, משנים רק אותם. בדיקה מוודאת ששמות המפתחות של החוזה לא מופיעים בקוד אחר.
- המנוע לא מייבא שום דבר מ-`web/` ולא מ-`allocator/`. התאום רץ כתהליך נפרד, מאחורי אותן שורות. מ-`sim/` מותר לו לייבא רק את `motion`, `elevator_machine`, `model` ו-`contract_io`.
- הדף קורא הקלטות ולא שום דבר אחר. קוד ה-JavaScript רק מצייר.
- בליבת המקצה אין קלט ופלט, אין שעון, אין הקצאת זיכרון דינמית ואין רקורסיה. הכול יושב בתוך אובייקט `Allocator` אחד. הגבולות הם קבועים עם שם, בקובץ כותרת אחד.
- כללי המעלית כתובים פעמיים, באותם שמות פונקציות ובאותו סדר: ב-Python וב-C (D24). קובצי הכללים ב-Python כתובים בצורה שדומה ל-C: לולאות פשוטות, בלי מיון ובלי מילונים. כך קובץ ה-C הוא תרגום שורה אחרי שורה.
- למעלית שתי מחלקות (D7): `ElevatorModel` היא המעלית כפי שנבנתה. `ElevatorMachine` מחזיקה את המצב שלה עכשיו (`elevator state`) ואת הכללים שמשנים אותו. המרצה אמר שמי שלא מפריד ביניהן עושה טעות גדולה מאוד (שיעור 18 בנובמבר).
- אותם מספרים במחשב ובלוח: רק `double`, עם `-ffp-contract=off`, ואותו סדר פעולות בשתי השפות.
- הקבצים `output.csv` ו-`stops.csv` ביחד הם יומן הסימולטור.

## ההודעות בין הסימולטור למקצה

כל הודעה היא שורה אחת בצורה `{"type": ..., "body": ...}`. הסימולטור שולח שורה ומחכה לשורה. ב-TCP מופעל `TCP_NODELAY` בשני הצדדים, כדי ששורות קצרות לא יחכו.

| נשלח | התוכן | התשובה | נבנה ב- |
|---|---|---|---|
| `config` | `SimulationConfig` מהחוזה | `ack`. הכול מתאפס, והשיטה חוזרת ל-`least_added_time` | M1 |
| `method` (שלנו, רשות) | `name`: `nearest_elevator` או `least_added_time` | `ack` | M1 |
| `state` | `ElevatorState` מהחוזה | `ack` | M1 |
| `request` | `Request` מהחוזה | `response` עם `Response` מהחוזה | M1 |
| `info` (שלנו, רשות) | ריק | `info`: גרסת הליבה, איפה היא רצה, השיטה, הגבולות, המונים (`contradictions`, `early_replays`, `play_overruns`, `events`, `visits`), ומספרי זיכרון וזמן | M1 |
| `service` (שלנו, רשות) | `elevator_id`, `time_s`, `in_service` | `ack` | M2b |
| `predict` (שלנו, לבדיקות) | `from`: מאיזו נסיעה להתחיל | `prediction`: לכל נסיעה פתוחה (`open trip`) מספר הבקשה, המעלית, וזמני האיסוף וההגעה שחושבו מראש. לכל מעלית, הזמן והקומה של פתיחת הדלתות הבאה. התשובה באה בדפים של עד 8 נסיעות (D45) | M2a |
| `explain` (שלנו, רשות) | `from`: מאיזו מעלית מועמדת להתחיל | `explanation`: לבקשה האחרונה, השיטה והמעלית שנבחרה. לכל מעלית מועמדת: העלות, הזמן של הנוסע עצמו, הזמן שנוסף, האיסוף, ההגעה לקומת המקור, כמה נשארים בחוץ בגללו, ואם יש מקום. אלה המספרים שנשמרו כשהבקשה נענתה. התשובה באה בדפים של עד 8 מעליות, לפי הסדר בקובץ (D49) | M2b |
| `wifi` (רק בלוח, רק בכבל) | `name` ו-`password`, או ריק כדי לשאול | `wifi`: אם הלוח מחובר, הכתובת שלו והפורט 3333. הסיסמה נשמרת בלוח ואף פעם לא נשלחת בחזרה (D15, D54) | M4 |
| `board` (רק בלוח) | ריק | `board`: סוג השבב, הזיכרון הפנוי, המחסנית הפנויה הקטנה ביותר, ומספר השורות שנענו. את הזמן לתשובה מודד המחשב (D54) | M4 |
| שורה פגומה | | `error` עם הודעה במילים פשוטות | M1 |

הסדר: `config` ראשונה. `method`, אם נשלחת, מיד אחריה. מ-M2b ברירת המחדל היא `least_added_time`.

| מקרה | מה קורה |
|---|---|
| שורה תקינה | אובייקט JSON אחד עם `type` ו-`body` בלבד, בלי מפתח לא מוכר, חסר או כפול, עם מספרים סופיים בטווח, ועד 16,384 בתים. הכללים ממוספרים V1 עד V12 (`tests/vectors/README.md`) |
| שורה פגומה | מקבלת `error` ולא משנה את המצב: בקשה תקינה אחריה מקבלת אותה תשובה כאילו השורה הפגומה לא הגיעה. קוד ה-C והתאום חייבים להסכים על כל שורה פגומה שמורה |
| `error`, או שתיקה של 5 שניות, על `config`, `state` או `request` | הריצה נעצרת עם הודעה ברורה, והקבצים שנכתבו נשמרים |
| `error` על הודעה משלנו | פירושו "לא נתמך", והריצה ממשיכה |
| כל `response` | נבדק: המעלית קיימת, עוצרת בשתי הקומות (כלל 8 בחוזה) ונמצאת בשירות. תשובה שגויה עוצרת את הריצה |
| מספרים | זמן נכתב בהודעה בדיוק מלא. תשובות מושוות כמספרים, לא כטקסט |

## תכנון מפורט: צד Python

הטבלאות והתרשימים בחלק הזה הושוו לקוד הגמור ב-2 בדצמבר 2026. בדיקה מחפשת בקוד כל שם שמופיע כאן. אם הקוד והמסמך לא מסכימים, מתקנים את המסמך.

| שם | קובץ | תפקיד | שדות ופעולות ציבוריות עיקריות |
|---|---|---|---|
| `SimConfig` | `sim/model.py` | הקונפיגורציה כולה | שדות: `seed`, `building` |
| `Building` | `sim/model.py` | הבניין | שדות: `name`, `floors`, `elevators`, `lobby_floor` |
| `ElevatorModel` | `sim/model.py` | המעלית כפי שנבנתה | שדות: `id`, `floors`, `initial_floor`, `max_weight_kg`, `max_persons`, זמני הדלתות, `v_max`, `accel` וזמני הכניסה. `serves(floor)` |
| `Request` | `sim/model.py` | בקשה אחת | שדות: `request_id`, `time_s`, `src`, `dst` |
| `StateReport` | `sim/model.py` | דיווח מצב אחד למקצה | שדות: `elevator_id`, `time_s`, `floor`, `queue`, `persons`, `load_kg` |
| `Trip` | `sim/model.py` | נוסע אחד, מהבקשה עד היעד | שדות: `number`, `request_id`, `first_id`, `t_first`, `t_req`, `src`, `dst`, `want`, `attempt`, `draw`, `pickup_s`, `dropoff_s`, `arrival_s`, `boarded_s`, `exited_s`, `left_s`, `elevator_id` |
| `Leg` | `sim/motion.py` | קטע נסיעה אחד בנוסחה | נבנה מ-`t0`, `x0`, `v0`, `target`, `v_max`, `accel`. שדה: `t_end`. `at(t)` מחזירה מיקום ומהירות |
| `ElevatorMachine` | `sim/elevator_machine.py` | המצב של מעלית אחת עכשיו, והכללים שמשנים אותו | שדות: `floor`, `phase`, `dir`, `leg`, `next_time`, `riders`, `waiting`, `left`, `t_doors`. פעולות: `assign(p, t)`, `on_event(t)`, `decide(t)`, `next_action(t)`, `next_dir(t)`, `boardable(t, d)`, `pick_target(x, v, d, current)`, `has_room()` |
| `RunSettings` | `sim/engine.py` | ההגדרות שלנו לריצה אחת | שדות: `passenger_weight_kg`, `out_of_service`, `method`, `ask_explain`, `ask_predict` |
| מנוע | `sim/engine.py` | מריץ את העולם | `run(config, requests, settings, allocator)` מחזירה `Recording` |
| `Recording` | `sim/recording.py` | מה שריצה משאירה | `snapshot(t)`, `save(folder)`, `load(folder)` |
| `Snapshot` | `sim/recording.py` | תמונת מצב קפואה ברגע `t` | שדות: `time_s`, `elevators`, `waiting`, `arrived` |
| `Transport` | `sim/link.py` | חיבור אחד | `send_line(text)`, `read_line(timeout_s)`, `close()`. הסוגים: `TcpTransport`, `SerialTransport`, `ProcessTransport` (תהליך בן), `CallableTransport` (קריאה בתוך התהליך, לבדיקות) |
| `WireAllocator` | `sim/link.py` | הצד של הסימולטור בשיחה | `configure(config)`, `set_method(name)`, `set_service(elevator_id, time_s, in_service)`, `report_state(state)`, `allocate(request)`, `explain()`, `predict()`, `info()`, `close()` |
| `TwinAllocator` | `allocator/twin/protocol.py` | התאום | `handle_line(line)` מחזירה שורת תשובה אחת |
| מתאם החוזה | `sim/contract_io.py` | הקוד היחיד ב-Python שמכיר את החוזה. הוא בודק את המבנה בעצמו, בלי חבילה נוספת. כשהחבילה `jsonschema` מותקנת, בדיקה מראה שהוא מסכים עם הסכמה של הכיתה | `load_config(path)`, `read_requests(path, config)`, `write_requests(path, requests)`, `write_output(path, rows)` |
| `Scenario` | `sim/scenario.py` | תרחיש טעון | `load_scenario(path)`, `run_settings(loaded, method)`, `load_comparison_set()` |
| מחולל | `sim/generator.py` | בקשות מפרופיל | `generate_requests(config, profile, count, mean_gap_s, entry_share, seed, out_of_service)` |
| מדדים | `sim/metrics.py` | המספרים של ריצה וטבלת ההשוואה | `run_metrics(recording)`, `compare(runs)`, `write_comparison(path, table)` |
| דף | `sim/page.py` | כותב את דף הצפייה | `make_page(recordings, comparison, run_info, out_path, recorded, tour)` |
| שורת הפקודה | `sim/__main__.py` | `python -m sim` | הפקודות: `demo`, `run`, `compare`, `generate`, `replay`, `page` |

הקובץ `recording.json` שומר לכל מעלית את קטעי התנועה שלה, את אירועי הדלתות ואת אירועי הנוסעים. הדף מחשב מיקומים באותן נוסחאות של `motion.py`, ובדיקה משווה ביניהם.

## תכנון מפורט: צד C

| פונקציה | מה היא עושה |
|---|---|
| `alloc_init(a)` | מאפסת את המקצה |
| `alloc_set_config(a, cfg)` | טוענת בניין ומעליות, בודקת גבולות |
| `alloc_set_method(a, method)` | בוחרת שיטה |
| `alloc_on_state(a, report)` | מעדכנת את המודל מדיווח מצב |
| `alloc_on_service(a, elevator, time_s, in_service)` | מסמנת אם מעלית בשירות או מושבתת |
| `alloc_on_request(a, rq, elevator_out)` | בוחרת מעלית לבקשה, ושומרת את המספרים של כל מעלית מועמדת |
| `alloc_predict(a, out, from, cap)` | מחזירה דף אחד של הזמנים שחושבו מראש, לבדיקות |
| `alloc_explain(a, page, rows, start, cap)` | מחזירה דף אחד של המעליות המועמדות בבקשה האחרונה |
| `choose_least(a)` | בוחרת לפי כללי השוויון של השיטה שלנו. ציבורית רק בשביל הבדיקות |
| `alloc_info(a, out)` | מחזירה גרסה, שיטה, מונים וגודל בזיכרון |
| `alloc_find_elevator(a, id)` | מוצאת מעלית לפי המזהה שלה |
| `protocol_handle_line(a, line, line_len, out, out_cap)` | מקבלת שורה אחת, כותבת תמיד שורת תשובה אחת ומחזירה את האורך שלה |

הפונקציות שמתחילות ב-`alloc_` מחזירות 0 או יותר בהצלחה, וקוד שגיאה שלילי עם שם בכישלון. `alloc_init` ו-`alloc_info` לא נכשלות ולא מחזירות כלום.

</div>

```mermaid
classDiagram
    class SimConfig {
        +int seed
        +Building building
    }
    class Building {
        +str name
        +list floors
        +list elevators
        +int lobby_floor
    }
    class ElevatorModel {
        +str id
        +list floors
        +int max_persons
        +float max_weight_kg
        +serves(floor) bool
    }
    class ElevatorMachine {
        +int floor
        +str phase
        +int dir
        +Leg leg
        +list riders
        +list waiting
        +assign(p, t)
        +on_event(t)
        +decide(t)
        +has_room() bool
    }
    class Leg {
        +float t0
        +float t_end
        +at(t) tuple
    }
    class Request {
        +str request_id
        +float time_s
        +int src
        +int dst
    }
    class Trip {
        +int number
        +str request_id
        +str first_id
        +float t_first
        +float t_req
        +float pickup_s
        +float dropoff_s
    }
    class engine {
        <<module>>
        +run(config, requests, settings, allocator) Recording
    }
    class RunSettings {
        +float passenger_weight_kg
        +tuple out_of_service
        +str method
    }
    class Recording {
        +snapshot(t) Snapshot
        +save(folder)
        +load(folder) Recording
    }
    class Snapshot
    class WireAllocator {
        +configure(config)
        +set_method(name)
        +set_service(elevator_id, time_s, in_service)
        +report_state(state)
        +allocate(request) str
        +explain() object
        +predict() object
        +info() dict
        +close()
    }
    class Transport {
        +send_line(text)
        +read_line(timeout_s) str
        +close()
    }
    class TwinAllocator {
        +handle_line(line) str
    }
    SimConfig *-- Building
    Building *-- ElevatorModel
    ElevatorMachine --> ElevatorModel : built as
    ElevatorMachine --> Leg : moves along
    ElevatorMachine o-- Trip : riders and waiting
    engine --> Request : reads
    engine --> RunSettings : reads
    engine --> ElevatorMachine : runs one per elevator
    engine --> WireAllocator : asks
    WireAllocator --> Transport : uses
    Transport ..> TwinAllocator : same lines as the C allocator
    engine --> Recording : writes
    Recording --> Snapshot : gives
```

```mermaid
sequenceDiagram
    participant S as Simulator, engine with WireAllocator
    participant A as Allocator, C stand-in or ESP32 or TwinAllocator
    S->>A: config with SimulationConfig
    A-->>S: ack
    S->>A: method, optional
    A-->>S: ack
    S->>A: service for an elevator that is out of service, optional
    A-->>S: ack
    loop the earliest pending item, until nothing is left
        alt an elevator event that is a departure
            Note over S: ElevatorMachine starts a leg or goes idle
            S->>A: state, the departure report
            A-->>S: ack
            Note over S: left-behind passengers become retry requests
        else a request, from the file or a retry
            loop every elevator, in config order
                S->>A: state with ElevatorState
                A-->>S: ack
            end
            S->>A: request with Request
            A-->>S: response with elevator_id
            Note over S: checks contract rule 8 and that the elevator is in service
            opt asked for: the demo, or run with --explain
                S->>A: explain, page by page
                A-->>S: explanation, every candidate's numbers
            end
        end
    end
    S->>A: info
    A-->>S: info, kept in recording.json
```

<div dir="rtl">

## שיטת ההקצאה

כל השיטות בוחרות רק מבין המעליות שעוצרות בקומת המקור ובקומת היעד, ושנמצאות בשירות.

**השיטה הפשוטה, `Nearest elevator`:**

- בוחרים את המעלית שהקומה האחרונה שדווחה עליה הכי קרובה, בקומות, לקומת המקור.
- מעלית מדווחת כמלאה כשבדיווח האחרון שלה `persons >= max_persons`, או `load_kg + 80 > max_weight_kg`. מדלגים על מעלית מלאה, כל עוד יש מעלית אחרת עם מקום.
- בשוויון: הראשונה בקובץ הקונפיגורציה.

**השיטה שלנו, `Least added time`:**

- לכל מעלית מועמדת המקצה מריץ קדימה את התוכנית שלה פעמיים: בלי הנוסע החדש, ואיתו. ההרצה לפי כללי העולם, כשכל זמני הכניסה שווים לממוצע.
- הוא בוחר את המעלית עם העלות הנמוכה ביותר, מבין המעליות שיש בהן מקום.

| מונח | ההגדרה |
|---|---|
| נשארים בחוץ בגללו | הנוסעים שנשארים בחוץ בתוכנית עם הנוסע החדש, ולא נשארים בחוץ בתוכנית בלעדיו. גם הנוסע החדש עצמו נספר |
| יש מקום | אף אחד לא נשאר בחוץ בגללו |
| עלות | הזמן הכולל של הנוסע החדש, ועוד הזמן שהוא מוסיף לכל נוסע שכבר שובץ למעלית הזו |
| הזמן שנוסף | סכום, עם הסימן שלו, של (זמן ההגעה ליעד עם הנוסע החדש, פחות זמן ההגעה ליעד בלעדיו), על הנוסעים שמגיעים בשתי התוכניות. מחברים לפי הסדר שבו הבקשות שלהם הגיעו |
| שוויון בעלות | עלויות במרחק של עד `0.000001` שניות מהנמוכה נחשבות שוות. ביניהן מנצח האיסוף המוקדם ביותר, וגם איסופים במרחק של עד `0.000001` שניות נחשבים שווים. אחר כך הראשונה בקובץ הקונפיגורציה |
| אם באף מעלית אין מקום | הכי מעט נוסעים שנשארים בחוץ בגללו. אחר כך ההגעה המוקדמת ביותר לקומת המקור: רגע פתיחת הדלתות של העצירה הראשונה שבה הנוסע עמד בתור (D19). גם כאן הפרש של עד `0.000001` שניות נחשב שוויון. אחר כך הראשונה בקובץ |
| האיסוף המוקדם, ההגעה המוקדמת (D19, תשובה של מאור מ-1 בדצמבר 2026, יומן השימוש, שורה 8) | "האיסוף המוקדם" ו"ההגעה המוקדמת לקומת המקור" הם אותו רגע. זו הפעם הראשונה שדלתות המעלית פתוחות לגמרי בקומת המקור, במעבר שהולך לכיוון של הנוסע. אם הדלתות כבר פתוחות, זה זמן הבקשה. השם השני משמש כשלא בטוח שהנוסע ייכנס. |

נוסע שמחכה הרבה: כל עוד יש מקום במעלית, הוא נכנס לכל המאוחר כשהמעלית חוזרת בכיוון שלו. בעומס יתר נוסע יכול להישאר בחוץ יותר מפעם אחת, ולכן מדווחים גם את הזמן הכולל הארוך ביותר ואת מספר הבקשות החוזרות.

**השיטה השלישית, עם חניה (D61):** בוחרת כמו השיטה שלנו, ומוסיפה חניה.

| מה | איך |
|---|---|
| לאן חונים | מעלית שמתפנה ונשארת ריקה נוסעת לקומה שממנה הגיעו הכי הרבה מ-20 הבקשות האחרונות, אם אין שם כבר מעלית |
| בקשה באמצע חניה | המעלית עוצרת בקומה הקרובה שאפשר לבלום בה, וממשיכה לנוסע |
| ההודעה `park` | המקצה שולח את המעלית ואת הקומה, בתשובה לדיווח של מעלית פנויה. בשיטות האחרות היא לא נשלחת |

קרדיט: בחירה לפי העלות שנוספת היא רעיון מוכר. רז מליח ושיראל, וגם שלומי, מתארים רעיונות קרובים. העלות, בדיקת המקום וכללי השוויון כאן הם שלנו.

## דיווחי מצב: איך המודל של המקצה נשאר נכון

- הסימולטור שולח `state` בשני מקרים. הראשון הוא דיווח יציאה (`departure report`): מעלית מתחילה קטע מעצירה, או נהיית פנויה. השני: על כל מעלית, רגע לפני כל `request`.
- המודל קובע בעצמו רק מה שאין בו אקראיות: הקטע, ההגעה ורגע פתיחת הדלתות, כולם בנוסחה.
- **עצירה נגמרת רק בדיווח היציאה שלה.** המודל אף פעם לא סוגר דלתות בעצמו, ולא מחליט בעצמו מי נכנס.

| נושא | הכלל |
|---|---|
| מתי לא נשלח דיווח | בהגעה לעצירה, וכשהדלתות נסגרות ונפתחות שוב |
| `persons`, `load_kg` | תמיד מלאים |
| `queue` | הקומה של העצירה הנוכחית נשארת ראשונה מההגעה עד שהקטע הבא מתחיל, גם כשהדלתות נסגרות ונפתחות שוב. בזמן תנועה, הראשונה היא היעד של הקטע |
| מה מדויק במודל | הקטע, ההגעה ורגע פתיחת הדלתות, גם אחרי שינוי יעד באמצע קטע |
| דיווח יציאה: הכיוון | לעבר הקומה הראשונה ב-`queue` |
| דיווח יציאה: מי נשאר בפנים | הנוסעים במודל שהיעד שלהם הוא לא הקומה הזו |
| דיווח יציאה: מי נכנס | הראשונים בתור, במספר `persons` פחות אלה שנשארו בפנים. התור: מי שמחכה בקומה הזו לכיוון הזה, לפי זמן הבקשה ואחר כך לפי סדר ההגעה |
| דיווח יציאה: שאר התור | יורד מהמודל, והם יבקשו שוב |
| דיווח יציאה: הקטע החדש | מתחיל ב-`time_s` של הדיווח |
| עותק לחיזוי (`look-ahead copy`) | עותק חד פעמי של התוכנית של מעלית אחת. המקצה מסתכל בו קדימה, בשביל העלות, `predict` ו-`explain`: מנגן את העצירה מרגע פתיחת הדלתות המדויק, בזמני כניסה ממוצעים, ואז מריץ את התוכנית עד הסוף |
| מונה הסתירות | דיווח שהמודל לא יכול להסביר מוסיף לו 1, והמודל של המעלית הזו מתיישר לפי הדיווח. עם הסימולטור שלנו המונה חייב להיות 0, בכל סטיית תקן של זמן הכניסה |

החלטה D20, תשובה של מאור מ-1 בדצמבר 2026 (יומן השימוש, שורה 8): מספר הנכנסים בעצירה הוא `persons` שדווח, פחות הנוסעים שנשארו בפנים. הנוסעים הראשונים בתור הכניסה, במספר הזה, נכנסו. השאר יורדים מהתוכנית ויבקשו שוב.

החלטה D26, מהסקירות של 1 בדצמבר 2026, לאישור של מאור: עצירה נגמרת רק בדיווח היציאה, והתור נקבע גם לפי הכיוון. בריצת ניסיון, מודל שסגר עצירות לפי השעון של עצמו יצא לפני המעלית האמיתית ב-54 אחוזים מהיציאות.

## גרסה 2: הדף החי

| חלק | מה הוא עושה | החלטה |
|---|---|---|
| `web/live/sim.js` | חוקי העולם של `sim/` ב-JavaScript, צעד אחרי צעד לפי השעון של הדף | D59 |
| `allocator.wasm` | קוד ה-C של המקצה, אותם קבצים, נבנה ל-WebAssembly. מספרים נכתבים ונקראים בדיוק כמו ב-Python | D59 |
| `contract.js` | קורא קבצים של הכיתה, גם במבנים של זוגות אחרים, ומסביר מה שינה | D59 |
| `scene.js`, `people.js` | הבניין בלילה, אנשים עם תפקידים, פס סבלנות, קומות בבנייה | D58, D62 |
| `board.js` | חיבור ללוח ESP32 בכבל מתוך הדפדפן: מהירות, Wi-Fi, בדיקה שהלוח עונה כמו הדף | D64 |
| כפתורי הורדה | `output.csv`, `stops.csv`, ויומן הריצה `session.jsonl` | D64, D65 |
| הכתובת | `GitHub Pages`, עם קוד QR | D66 |

## כל הפרמטרים

| פרמטר | מקור | יחידה או ערכים | הסבר |
|---|---|---|---|
| `seed` | חוזה | מספר שלם | גרעין האקראיות של הריצה |
| `building.name` | חוזה | טקסט | שם הבניין |
| `building.address` | חוזה, רשות | טקסט | כתובת, למידע בלבד |
| `building.floors` | חוזה | טווח `min`, `max` או מערך | כל הקומות בבניין |
| `metadata.building_type` | חוזה, רשות | `office`, `residential`, `hotel`, `hospital`, `mixed` | סוג הבניין |
| `metadata.lobby_floor` | חוזה, רשות | קומה | קומת הכניסה הראשית |
| `metadata.occupants` | חוזה, רשות | מספר שלם | כמה אנשים בבניין, בערך |
| `metadata.timezone` | חוזה, רשות | טקסט | לתצוגה בלבד |
| `metadata.notes` | חוזה, רשות | טקסט | הערות לבני אדם |
| `id` | חוזה, מעלית | טקסט | מזהה ייחודי |
| `floors` | חוזה, מעלית | טווח או מערך | הקומות שהמעלית עוצרת בהן |
| `initial_floor` | חוזה, מעלית | קומה | איפה היא עומדת בזמן 0, בדלתות סגורות |
| `max_weight_kg` | חוזה, מעלית | ק"ג | משקל נוסעים מרבי |
| `max_persons` | חוזה, מעלית | מספר שלם | מספר נוסעים מרבי |
| `door_open_s` | חוזה, מעלית | שניות | מעצירה עד דלתות פתוחות לגמרי |
| `door_close_s` | חוזה, מעלית | שניות | מתחילת הסגירה עד שאפשר לנסוע |
| `max_speed_floors_per_s` | חוזה, מעלית | קומות לשנייה | מהירות מרבית |
| `acceleration_floors_per_s2` | חוזה, מעלית | קומות לשנייה בריבוע | תאוצה. הבלימה שווה לה |
| `boarding_time_s.mean` | חוזה, מעלית | שניות | ממוצע זמן הכניסה של נוסע אחד |
| `boarding_time_s.std` | חוזה, מעלית | שניות | סטיית תקן. 0 נותן תמיד את הממוצע |
| `boarding_time_s.min` | חוזה, מעלית | שניות | הערך הקטן ביותר שמותר |
| `elevator_id`, `time_s`, `floor`, `queue`, `persons`, `load_kg` | חוזה, דיווח מצב | לפי סעיף 8 בחוזה | מה שהסימולטור מדווח למקצה |
| `request_id`, `time_s`, `src`, `dst` | חוזה, בקשה | לפי סעיף 9 בחוזה | בקשה של נוסע אחד |
| `request_id`, `elevator_id` | חוזה, תשובה | לפי סעיף 10 בחוזה | המעלית שנבחרה |
| `name`, `title` | שלנו, קובץ התרחיש | טקסט | שם התרחיש, וכותרת בעברית ובאנגלית |
| `config` | שלנו, קובץ התרחיש | שם קובץ | קובץ קונפיגורציה של החוזה, בלי שינוי |
| `requests` או `traffic` | שלנו, קובץ התרחיש | בדיוק אחד מהשניים | רשימת בקשות שמורה, או הגדרות למחולל |
| `traffic.profile` | שלנו, קובץ התרחיש | `morning_up`, `lunch`, `afternoon_down`, `mixed` | איזה סוג תנועה המחולל מייצר |
| `traffic.requests` | שלנו, קובץ התרחיש | מספר שלם, 1 עד 10,000 | כמה בקשות לייצר (D51) |
| `traffic.mean_gap_s` | שלנו, קובץ התרחיש | שניות, 0.1 עד 3,600 | הרווח הממוצע בין שתי בקשות. הרווחים מוגרלים ומעוגלים למאית שנייה, ואף פעם לא שתי בקשות באותו זמן (D51) |
| `traffic.entry_share` | שלנו, קובץ התרחיש | מספר בין 0 ל-1. אם לא כתוב ערך: 0.85 | איזה חלק מהנסיעות עובר בקומת כניסה, כלומר בקומת הלובי או באחת הקומות שמתחתיה. בבוקר הן מתחילות שם, אחר הצהריים הן נגמרות שם, ובצהריים הן יורדות ללובי ועולות ממנו. בתנועה מעורבת לא משתמשים בו |
| `LOBBY_SHARE` | שלנו, קבוע במחולל | 0.7 | מהנסיעות של קומות הכניסה, החלק שעובר בלובי עצמו. השאר מתחלקות שווה בין הקומות שמתחת ללובי (D50) |
| `LUNCH_WAVES` | שלנו, קבוע במחולל | 4 | בצהריים: ארבעה גלים, למטה, למעלה, למטה, למעלה (D50) |
| עומס ההשוואה | שלנו, סט ההשוואה | 10 בקשות לכל מעלית פעילה בכל 5 דקות | אותו כלל בכל בניין ובכל פרופיל, 5 זרעים לכל שורה, 40 תרחישים נעולים בגיבוב (D50, D51) |
| `traffic.seed` | שלנו, קובץ התרחיש | מספר שלם | הגרעין של המחולל |
| `passenger_weight_kg` | שלנו, קובץ התרחיש | ק"ג | המשקל של נוסע אחד: 80 (D11), ובבדיקת הנוסעים הכבדים 120. בחוזה אין משקל. המקצה מניח 80 ק"ג עד שדיווח עם נוסעים מודד את המשקל, ומאז את המשקל האחרון שנמדד (D47) |
| `out_of_service` | שלנו, קובץ התרחיש | רשימה של מזהי מעליות | המעליות שמושבתות לכל הריצה |
| שיטה | שלנו, הודעת `method` | `nearest_elevator`, `least_added_time` | ברירת המחדל מ-M2b: `least_added_time` |
| גבולות המקצה | שלנו, קובץ הגבולות של ליבת ה-C | 16 מעליות, 128 קומות מהנמוכה עד הגבוהה, 512 נסיעות פתוחות, 16,384 בתים בשורה, 4,096 בתים בתשובה, 31 בתים במזהה, 8 נסיעות בדף של `predict`, 8 מעליות בדף של `explain` | מעבר לגבול המקצה עונה `error`. אותם גבולות במחשב ובשבב |
| תקציב זיכרון | שלנו, המקצה | 72 KB | כל האובייקט `Allocator`. מעליו בדיקת C ובניית הקושחה נכשלות |
| זיכרון קבוע בשבב | שלנו, בניית הקושחה | 118,000 בתים | מעליו בניית הקושחה ב-CI נכשלת |
| `max_play_events(trips)` | שלנו, כללי המעלית | `8 * trips + 64` אירועים | השומר של עותק לחיזוי: עותק שעובר אותו נחשב כמעלית בלי מקום (D52) |
| `MAX_QUEUE_REPORT` | שלנו, דיווח מצב | 32 קומות | הכי הרבה קומות ב-`queue` של דיווח אחד |
| זמן מרבי לתשובה | שלנו, הסימולטור | 5 שניות | אחריו הריצה נעצרת |
| פורט ה-Wi-Fi | שלנו, הקושחה | 3333 | הלוח עונה שם ב-TCP, ללקוח אחד בכל פעם |
| `wifi.local.txt` | שלנו, קובץ מקומי שלא נכנס למאגר | שורה 1: שם הרשת, שורה 2: הסיסמה | `Flash Board.bat` שולח אותו ללוח בכבל. הסיסמה לא מודפסת ולא נכתבת ליומן |
| `TIE_BAND_S` | שלנו, קבוע | `0.000001` שניות | עלויות או זמני איסוף קרובים כל כך נחשבים שווים |
| `EPS` | שלנו, קבוע | `0.000000001` | שני זמנים או שני מיקומים קרובים כל כך הם אותו דבר |
| `BRAKE_SLACK` | שלנו, קבוע | `0.0000001` קומות | מרווח קטן בבדיקה אם המעלית מספיקה לבלום |
| ספרות בפלט | שלנו, `output.csv` | 2 ספרות אחרי הנקודה | החוזה לא קובע |

</div>
