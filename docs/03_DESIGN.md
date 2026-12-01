<div dir="rtl">

# תכנון

## תכנון ברמה גבוהה

- **הסימולטור** (Python, במחשב) מחזיק את העולם: מעליות, דלתות, נוסעים וזמן. הוא רץ בלי מסך ומקליט את הריצה.
- **המקצה** (C) עונה לכל בקשה על שאלה אחת: איזו מעלית? הוא מחזיק מודל משלו של המעליות. אותו קוד מקור נבנה פעמיים: כמחליף (`stand-in`) במחשב, וכקושחה ללוח ESP32.
- שני הצדדים מדברים רק בהודעות: הודעת JSON אחת בכל שורה, ב-TCP. גוף ההודעה הוא לפי החוזה. יש עוד שלוש הודעות משלנו, והן לא חובה. הסימולטור לא יודע אם מולו המחליף או הלוח.
- **דף הצפייה** מנגן הקלטה (`recording`) של ריצה שהסתיימה. הוא אף פעם לא מריץ את הסימולטור.

</div>

```mermaid
flowchart LR
    CFG["config.json (class contract)"] --> GEN["Request generator"]
    SCN["scenario.json (our settings)"] --> GEN
    CFG --> SIM["Simulator, Python, on the PC"]
    SCN --> SIM
    GEN -->|"requests.csv"| SIM
    SIM -->|"output.csv, stops.csv, retries.csv"| RES["Results and charts"]
    SIM -->|"recording.json"| WEB["replay.html, browser page, replay only"]
    SIM <-->|"one JSON line each way, TCP"| CORE["Allocator core, C, one source"]
    CORE --- PCS["PC stand-in, 127.0.0.1"]
    CORE --- ESP["ESP32 board, Wi-Fi"]
```

<div dir="rtl">

| רכיב | שפה | תיקייה | תפקיד |
|---|---|---|---|
| סימולטור | Python | `sim/` | אירועים, תנועה, דלתות, כניסה ויציאה, קיבולת, בקשות חוזרות |
| מתאם החוזה | Python | `sim/contract_io.py` | קורא קונפיגורציה ובקשות, כותב פלט, בודק את כללי החוזה |
| מחולל בקשות | Python | `sim/generator.py` | פרופילים של תנועה, כותב `requests.csv` |
| קישור | Python | `sim/link.py` | שולח שורה ומחכה לשורה, ב-TCP |
| ליבת המקצה | C | `allocator/core/` | המודל של המעליות, שתי השיטות, הפרוטוקול |
| מחליף | C | `allocator/host/` | שרת TCP במחשב, בכתובת `127.0.0.1` |
| קושחה | C | `allocator/esp32/` | עטיפה דקה ללוח: Wi-Fi ושרת TCP |
| דף צפייה | JavaScript | `web/` | מנגן הקלטות: מרוץ, מהירויות, עברית ואנגלית |
| כלים | Python | `tools/` | דוח בדיקות, באגים שתולים, ספירת מילים, בדיקת כיווניות, סרטון |

## חוקי הפרדה

- רק שני קבצים מכירים את מבנה החוזה: `sim/contract_io.py` ו-`allocator/core/protocol.c`. אם הכיתה משנה את החוזה, משנים רק אותם.
- `sim/` לא מייבא שום דבר מ-`web/`. הדף קורא הקלטות ולא שום דבר אחר.
- בליבת המקצה אין קלט ופלט, אין שעון ואין הקצאת זיכרון דינמית. הגבולות הם קבועים בקובץ `limits.h`.
- למעלית שתי מחלקות: המודל שלה כפי שנבנתה, והמצב שלה עכשיו (`elevator state`). המרצה קרא להפרדה הזו קריטית.
- אותם מספרים במחשב ובלוח: `double` בשני הצדדים, עם `-ffp-contract=off`.

## ההודעות בין הסימולטור למקצה

כל הודעה היא שורה אחת בצורה `{"type": ..., "body": ...}`. הסימולטור שולח שורה ומחכה לשורה. בשני הצדדים מופעל `TCP_NODELAY`, כדי ששורות קצרות לא יחכו.

| נשלח | התוכן | התשובה | נבנה ב- |
|---|---|---|---|
| `config` | `SimulationConfig` מהחוזה | `ack`, והכול מתאפס | M1 |
| `state` | `ElevatorState` מהחוזה | `ack` | M1 |
| `request` | `Request` מהחוזה | `response` עם `Response` מהחוזה | M1 |
| `method` (שלנו, רשות) | שם השיטה: `nearest_elevator` או `least_added_time` | `ack` | M1 |
| `service` (שלנו, רשות) | `elevator_id`, `time_s`, `in_service` | `ack` | M2b |
| `predict` (שלנו, לבדיקות) | ריק | `prediction`: זמני איסוף והגעה חזויים לכל נסיעה פתוחה (`open trip`) | M2a |

- שורה פגומה מקבלת `error` עם הודעה.
- `error`, או שתיקה של 5 שניות, על `config`, `state` או `request`: הריצה נעצרת עם הודעה ברורה, והקבצים שנכתבו נשמרים.
- כל `response` נבדק מול כלל 8 בחוזה. תשובה שגויה עוצרת את הריצה.

## תכנון מפורט: צד Python

| שם | קובץ | תפקיד | פעולות ציבוריות עיקריות |
|---|---|---|---|
| `SimConfig` | `sim/model.py` | הקונפיגורציה כולה | שדות: `seed`, `building` |
| `Building` | `sim/model.py` | הבניין | שדות: `name`, `floors`, `elevators`, `lobby_floor`. `serving(src, dst)` מחזירה את המעליות שעוצרות בשתי הקומות |
| `ElevatorModel` | `sim/model.py` | המעלית כפי שנבנתה | שדות לפי החוזה. `serves(floor)` |
| `ElevatorState` | `sim/model.py` | המעלית עכשיו | שדות: מיקום, כיוון, מצב דלתות, נוסעים בפנים, ממתינים, עצירות מתוכננות. `has_room(weight_kg)` |
| `Request` | `sim/model.py` | בקשה אחת | שדות: `request_id`, `time_s`, `src`, `dst` |
| `Trip` | `sim/model.py` | נוסע משובץ | שדות: הבקשה, המעלית, זמן הבקשה הראשונה, זמני איסוף והגעה. `total_time()`, `waiting_time()` |
| תנועה | `sim/motion.py` | זמן ומיקום בנוסחה | `travel_time(distance_floors, v_max, accel)`, `travel_time_moving(distance_floors, v0, v_max, accel)`, `position_at(leg, t)` |
| כלל המעלית | `sim/elevator_policy.py` | סדר העצירות ומי נכנס | `next_stop(model, state)`, `may_board(state, trip)` |
| `Engine` | `sim/engine.py` | מריץ את העולם | `run(config, requests, scenario, client)` מחזירה `Recording` |
| `Recording` | `sim/recording.py` | מה שריצה משאירה | `snapshot(t)`, `save(folder)`, `load(folder)`. הפונקציה `make_page(recordings, out_html)` כותבת את דף הצפייה |
| `Snapshot` | `sim/recording.py` | תמונת מצב קפואה ברגע `t` | שדות: מעליות, דלתות, נוסעים, מספרים |
| מחולל | `sim/generator.py` | בקשות לפי פרופיל | `generate(config, scenario)` מחזירה רשימת `Request` |
| `Transport` | `sim/link.py` | חיבור TCP | `send_line(text)`, `read_line(timeout_s)`, `close()` |
| `AllocatorClient` | `sim/link.py` | הצד של הסימולטור בשיחה | `configure(config)`, `set_method(name)`, `report_state(state)`, `allocate(request)`, `set_service(elevator_id, time_s, in_service)`, `predict()` |
| מדדים | `sim/metrics.py` | מספרים וטבלת השוואה | `summarize(recording)`, `compare(recordings)` |
| מתאם החוזה | `sim/contract_io.py` | הקוד היחיד ב-Python שמכיר את החוזה | `load_config(path)`, `read_requests(path, config)`, `write_output(path, events)` |

- `recording.json` שומר לכל מעלית את קטעי התנועה שלה, את אירועי הדלתות ואת אירועי הנוסעים. הדף מחשב מיקומים באותן נוסחאות של `motion.py`, ובדיקה משווה ביניהם.
- בקשות עם אותו זמן נשארות בסדר שלהן בקובץ.

## תכנון מפורט: צד C

| פונקציה | מה היא עושה |
|---|---|
| `alloc_init(a)` | מאפסת את המקצה |
| `alloc_set_config(a, cfg)` | טוענת בניין ומעליות, בודקת גבולות |
| `alloc_set_method(a, method)` | בוחרת שיטה |
| `alloc_on_state(a, report)` | מעדכנת את המודל מדיווח מצב |
| `alloc_on_service(a, elevator, time_s, in_service)` | מסמנת מעלית כמושבתת או כחוזרת לשירות |
| `alloc_on_request(a, rq, elevator_out)` | בוחרת מעלית לבקשה |
| `alloc_predict(a, out, cap)` | מחזירה את הזמנים החזויים, לבדיקות |
| `protocol_handle_line(a, line, out, out_cap)` | מקבלת שורה אחת, כותבת תמיד שורת תשובה אחת ומחזירה את האורך שלה |

הפונקציות שמתחילות ב-`alloc_` מחזירות 0 או יותר בהצלחה, וקוד שגיאה שלילי עם שם בכישלון.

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
        +serving(src, dst) list
    }
    class ElevatorModel {
        +str id
        +list floors
        +int max_persons
        +float max_weight_kg
        +serves(floor) bool
    }
    class ElevatorState {
        +float position
        +int direction
        +list riders
        +list planned_stops
        +has_room(weight_kg) bool
    }
    class Request {
        +str request_id
        +float time_s
        +int src
        +int dst
    }
    class Trip {
        +Request request
        +str elevator_id
        +float first_request_s
        +total_time() float
        +waiting_time() float
    }
    class Engine {
        +run(config, requests, scenario, client) Recording
    }
    class Recording {
        +snapshot(t) Snapshot
        +save(folder)
        +load(folder) Recording
    }
    class Snapshot
    class AllocatorClient {
        +configure(config)
        +set_method(name)
        +report_state(state)
        +allocate(request) str
        +set_service(elevator_id, time_s, in_service)
        +predict() Prediction
    }
    class Transport {
        +send_line(text)
        +read_line(timeout_s) str
        +close()
    }
    SimConfig *-- Building
    Building *-- ElevatorModel
    ElevatorState --> ElevatorModel : built as
    Trip --> Request
    Engine --> ElevatorState : moves
    Engine --> Trip : tracks
    Engine --> AllocatorClient : asks
    AllocatorClient --> Transport : uses
    Engine --> Recording : writes
    Recording --> Snapshot : gives
```

```mermaid
sequenceDiagram
    participant S as Simulator in Python on the PC
    participant A as Allocator in C, stand-in or ESP32
    S->>A: config with SimulationConfig
    A-->>S: ack
    S->>A: method, optional
    A-->>S: ack
    loop every request
        loop every elevator
            S->>A: state with ElevatorState
            A-->>S: ack
        end
        S->>A: request with Request
        A-->>S: response with elevator_id
        Note over S: checks contract rule 8
    end
    Note over S,A: also at any time in the run, when an elevator leaves a stop or becomes idle
    S->>A: state, the departure report
    A-->>S: ack
```

<div dir="rtl">

## שיטת ההקצאה

שתי השיטות בוחרות רק מבין המעליות שעוצרות בקומת המקור ובקומת היעד, ושנמצאות בשירות.

**`Nearest elevator`, השיטה הפשוטה:**

- בוחרים את המעלית שהקומה האחרונה שדווחה עליה הכי קרובה לקומת המקור.
- מדלגים על מעלית שדווחה מלאה, כל עוד יש מעלית אחרת עם מקום.
- בשוויון: הראשונה בקובץ הקונפיגורציה.

**`Least added time`, השיטה שלנו:**

- לכל מעלית מועמדת המקצה מריץ קדימה את התוכנית שלה פעמיים: בלי הנוסע החדש, ואיתו. ההרצה לפי כללי העולם, כשכל זמני הכניסה שווים לממוצע.
- **עלות:** הזמן הכולל של הנוסע החדש, ועוד הזמן שהוא מוסיף לכל נוסע שכבר שובץ למעלית הזו.
- **יש מקום:** בתוכנית עם הנוסע החדש הוא נכנס, ואף נוסע אחר לא נשאר בחוץ בגללו.
- **בחירה:** העלות הנמוכה ביותר מבין המעליות שיש בהן מקום. עלויות במרחק של עד `0.000001` שניות מהנמוכה נחשבות שוות. ביניהן מנצח האיסוף המוקדם ביותר, ואחריו הראשונה בקובץ הקונפיגורציה.
- **אם באף מעלית אין מקום:** הכי מעט נוסעים שנשארים בחוץ בגלל הנוסע החדש. אחר כך ההגעה המוקדמת ביותר לקומת המקור. אחר כך הראשונה בקובץ.
- **הרעבה:** כל עוד יש מקום, המעבר מגביל כל המתנה. בעומס יתר נוסע יכול להישאר בחוץ יותר מפעם אחת, ולכן מדווחים גם את הזמן הארוך ביותר ואת מספר הבקשות החוזרות.

החלטה D19, מאור אישר ב-1 בדצמבר 2026: "האיסוף המוקדם" ו"ההגעה המוקדמת לקומת המקור" הם אותו רגע. זו הפעם הראשונה שדלתות המעלית פתוחות לגמרי בקומת המקור, במעבר שהולך לכיוון של הנוסע. אם הדלתות כבר פתוחות, זה זמן הבקשה. השם השני משמש כשלא בטוח שהנוסע ייכנס.

קרדיט: בחירה לפי העלות שנוספת היא רעיון מוכר. רז מליח ושיראל, וגם שלומי, מתארים רעיונות קרובים. העלות, בדיקת המקום וכללי השוויון כאן הם שלנו.

## דיווחי מצב: איך המודל של המקצה נשאר נכון

- הסימולטור שולח `state` על מעלית ברגע שהיא יוצאת מעצירה או נהיית פנויה. זה דיווח יציאה (`departure report`).
- הוא שולח `state` על כל המעליות גם רגע לפני כל `request`. השדות `persons` ו-`load_kg` תמיד מלאים.
- ב-`queue`, הקומה של העצירה הנוכחית נשארת ראשונה עד שהמעלית יוצאת ממנה.
- בין דיווח לדיווח המקצה מקדם את המודל שלו בעצמו.
- הדיווח הראשון אחרי עצירה שבו `queue` כבר לא מתחיל בקומה הזו הוא דיווח היציאה. ה-`time_s` שלו נהיה השעון של המודל למעלית הזו, ו-`persons` קובע מי נכנס.
- מדיווח היציאה והלאה, רגע פתיחת הדלתות הבא ידוע בדיוק: בזמני תנועה ודלתות אין אקראיות.
- דיווח שסותר את המודל (קומה אחרת או סדר עצירות אחר) מאפס את המודל של המעלית הזו לפי הדיווח.

החלטה D20, מאור אישר ב-1 בדצמבר 2026: מספר הנכנסים בעצירה הוא `persons` שדווח, פחות הנוסעים שנשארו בפנים. הנוסעים הראשונים בתור הכניסה, במספר הזה, נכנסו. השאר יורדים מהתוכנית ויבקשו שוב.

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
| משקל נוסע | שלנו, קובץ התרחיש | 80 ק"ג | בחוזה אין משקל. גם המקצה מניח 80 ק"ג |
| השבתות | שלנו, קובץ התרחיש | מעלית, ומאיזה זמן | חובה: לכל הריצה. תוספת: מאמצע הריצה |
| פרופיל תנועה | שלנו, קובץ התרחיש | בוקר, צהריים, אחר הצהריים, מעורב | איזה סוג תנועה המחולל מייצר |
| רמת עומס | שלנו, קובץ התרחיש | רגיל או עומס יתר | כמה צפופות הבקשות |
| חלק הנסיעות מהלובי | שלנו, קובץ התרחיש | אחוז | בפרופיל הבוקר: כמה נסיעות מתחילות ב-`lobby_floor` |
| שיטה | שלנו, הודעת `method` | `nearest_elevator`, `least_added_time` | ברירת המחדל מ-M2b: `least_added_time` |
| גבולות המקצה | שלנו, `limits.h` | 16 מעליות, 128 קומות, 512 נסיעות פתוחות, 16,384 בתים בשורה | מעבר לגבול המקצה עונה `error` |
| זמן מרבי לתשובה | שלנו, הסימולטור | 5 שניות | אחריו הריצה נעצרת |
| טווח שוויון בעלות | שלנו, המקצה | `0.000001` שניות | עלויות קרובות כל כך נחשבות שוות |
| ספרות בפלט | שלנו, `output.csv` | 2 ספרות אחרי הנקודה | החוזה לא קובע |

</div>
