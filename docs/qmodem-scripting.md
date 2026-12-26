# Classic DOS QModem Scripting Language (`.SCR`) — Authoritative Specification & Reference Guide

> **Target Versions:** QModem 4.5 / 4.51 / 4.52 (The Forbin Project / Mustang Software, 1991–1993), with verified compatibility notes for QModem 4.2, 4.6, 5.0, QmodemPro 1.0–1.52 (DOS), and QmodemPro for Windows (SLIQ).
>
> **Audience:** Both BBS users authoring `.SCR` automation scripts and engineers implementing a parser, static validator, and runtime interpreter in `bbsterm`.

---

## 1. Primary Sources & Verification Basis

Every lexical rule, keyword, system variable, error code, and edge case in this specification was verified directly against primary historical artifacts rather than secondary summaries:

1. **QModem 4.51 Official Turbo Pascal Source Code** (John Friel III, early 1992 release archived at `AaronFriel/qmodem-4.51`):
   - `SCRIPTS.PAS` — Keyword table (88 entries), error message table, tokenizer (`Get_Token`, `Get_Next_Token`), `$` substitution (`Parse_Substitute`), `^` control-character expansion (`Control_Substitute`), debugger, and `ESC` abort handler.
   - `SCRIPTS2.PAS` — File opening (`Open_Script`), label indexing (`Locate_All_Labels`), jump resolution (`Search_Script`), `RETURN`, `TURNON`/`TURNOFF`, `STRING`, `GRAPHICS`, `CAPTURE`, `LOG`, `LOADFON`, `LOADKEY`, `FKEY`, `DOWNLOAD`, `UPLOAD`.
   - `SCRIPTS4.PAS` — Main interpreter loop (`Call_Script_Overlay`), `IF` (including `Pad_If`), `DELAY`, `PAUSE`, `EGA`, `DISPLAY`/`DISPLAYLN`, `GOTOXY`, `COLOR*`, `GOTO`, `GOSUB`, `SCRIPT`, `EXIST`, `GETSCR`/`PUTSCR`, `OPENFILE`/`READFILE`/`WRITEFILE`/`CLOSEFILE`, `HOST`, `WAITFOR` (`Script_Input_Output`), `WHEN` matching (`Check_for_Whens`), `SEND`.
   - `SCRIPTS5.PAS` — `TIMEOUT`, `DRIVE`, `CHDIR`, `EDIT`, `BREAK`, `SETCOMM`, `FLUSH`, `HANGUP`, `DIAL`, `WAITUNTIL`, `DOS`/`BIGDOS`, `BEEP`, `PORT`, `SYSTEM`, `PUSH`/`POP`, `GET`/`GETR`/`GETN`/`GETNR`/`GETX`, `INKEY`, `DEBUG`, `WHEN` registration, `NOTE`, `WRITE`/`WRITELN`, `ATWRITE`, `WINDOW`/`BOX`, `ASSIGN`, `INCR`/`DECR`, `STAMP`.
   - `QDIAL.PAS`, `QDIAL2.PAS`, `PROCS.PAS`, `EMULS.PAS`, `KEY.PAS`, `INITIAL.PAS` — `PW_` / `Parse_Write_Modem` / `Parse_String` escape handling, `LastCommString` ring buffer, `Script_String_Num`, `Set_Emulation_ST`, QuickLearn script generator, and stack/table limits.
2. **QModem v4.5 Official User Manual (~1992, Mustang Software, Inc.)**, Chapter 6 (*"Qmodem Script Language"*, pp. 190–264) & Chapter 4 (*"Tag Multiple"*, pp. 88–90).
3. **QModem v4.52 Gateway 2000 Edition (1993)** binary (`QMODEM.OVR`, `QMPRO.TXT`) — verified bit-for-bit identical 88-keyword table to QModem 4.51.
4. **QmodemPro v1.52 for DOS (1994)** binary (`QMPRO.OVR`, `README.QMP`) — verified exact superset of the classic `.SCR` language (+6 keywords, +8 system variables, `GROUP=` dial support, and **zero** SLIQ engine).
5. **Real-world 1990s BBS `.SCR` scripts** (`COLONIZE.SCR` for Trade Wars 2002 on QModem 4.5; `RUNWAY.SCR` automated QMail/QWK mail-run script) — verified authentic idioms and parser quirks in production use.

Where the published 4.5 manual and the 4.51/4.52 Pascal implementation diverge (e.g., `DECR 0` wraparound, `Max_Whens`, `^m` lowercase bug, undocumented `SEND ... PACE=n`, undocumented `$INKEY`), both are explicitly noted.

---

## 2. History, Versions & Dialects

### 2.1 Version Lineage

| Release | Publisher / Era | Script Language | Extension | Notes |
| --- | --- | --- | --- | --- |
| **QModem SST 3.x – 4.2x** | The Forbin Project (John Friel III), 1987–1990 | Classic `.SCR` | `.SCR` | Established the core line-oriented `WAITFOR`/`SEND`/`WHEN`/`IF`/`GOTO`/`GOSUB`/`STRING`/`ASSIGN` language (`Max_Whens = 10` in early 4.x). |
| **QModem 4.5 / 4.51 / 4.52 / 4.6** | The Forbin Project → Mustang Software, 1991–1993 | **Classic `.SCR` (Canonical)** | `.SCR` | Full 88-keyword interpreter verified in this document. Note: "Lite" / `GG` builds omitted `HOST` and/or scripting. |
| **QModem 5.0 / 5.01** | Mustang Software, Jan 1992 | Classic `.SCR` | `.SCR` | First commercial retail release by Mustang; same classic `.SCR` engine as 4.5x. |
| **QmodemPro 1.0 – 1.52 (DOS)** | Mustang Software, Dec 1992–1994 | **Classic `.SCR` (Extended)** | `.SCR` | Complete rewrite of the terminal app, **retaining the exact classic `.SCR` interpreter** with 6 added keywords (`DELETEF`, `DEVICE`, `RENAMEF`, `RIPKEY`, `RIPMOUSE`, `VIDEO`), 8 added `$` variables, and `DIAL "GROUP=..."`. |
| **QmodemPro for Windows 1.x / Win95 2.x** | Mustang Software, 1994–1996 | **SLIQ** | `.SLQ` / `.SLC` | **Completely different language.** Compiled, structured BASIC-like language (*Script Language Interface for QmodemPro*) with `DO...LOOP`, `DIALOG` templates, and Windows DLL calls. |

> [!IMPORTANT]
> **Clearing up a common myth:** Many retrospective web summaries mistakenly state that QmodemPro for DOS replaced `.SCR` with SLIQ. Inspection of the actual `QMPRO.OVR` binary from QmodemPro 1.52 for DOS confirms it contains the exact classic `.SCR` keyword table (`8_BIT` through `XON/XOFF`) and **no SLIQ engine**. Classic DOS QModem scripting—across 4.2, 4.5, 4.6, 5.0, and QmodemPro DOS 1.x—is this `.SCR` language. SLIQ is exclusive to QmodemPro for Windows.

### 2.2 Script Invocation & File Conventions

- **File format:** Plain ASCII (or CP437) text files, one statement per line, traditionally CR/LF-delimited (modern interpreters should accept both `\r\n` and `\n`).
- **Default extension:** `.SCR` (automatically appended if omitted when resolving script filenames).
- **Four ways scripts were launched in DOS QModem:**
  1. **Command-line autostart:** `QMODEM /S=DOFIRST.SCR`
  2. **Manual execution:** `Alt-F` (prompts for script filename and optional space-separated parameters `$0`–`$9`).
  3. **Linked script (auto-logon):** Attached to a phonebook (`.FON`) entry; runs automatically on connect and populates connect variables (`$BOARD`, `$NUMBER`, `$PASSWORD`, etc.).
  4. **Function-key macro / QuickLearn:** Invoked via F-key macro or recorded interactively via `Alt-Q` (QuickLearn).

---

## 3. Lexical Structure & Line-Processing Pipeline

QModem's interpreter is **line-oriented** and **interpreted dynamically** (there is no separate compile pass except an initial pre-scan of labels when a file is opened). Every non-label line passes through **four exact stages** inside `Get_Next_Token` (`SCRIPTS.PAS`):

```
Raw line from .SCR file (max 254 bytes)
  │
  ▼  Stage 1: Line read & tab expansion
     - Error 254 if raw line length > 254
     - Append trailing space; DeTab(line, 1) replaces every TAB (0x09) with 1 space
  │
  ▼  Stage 2: '$' Variable & Macro Substitution (Parse_Substitute)
     - Skipped during initial label scan (Locate_All_Labels)
     - '$$' -> temporary literal sentinel (^Z)
     - Each remaining '$' expands a system variable, condition macro, or user variable
     - Expanded line > 254 bytes -> Error 253; unknown $name -> Error 252
     - Restores literal '$' sentinels; preserves internal #255-escaped quotes/'$'
  │
  ▼  Stage 3: '^' Control-Character Substitution (Control_Substitute)
     - Skipped during initial label scan
     - '^^' stays '^^' (later unescaped to '^' by output routines)
     - '^A'..'_' -> ASCII control bytes 0x01..0x1F (see §3.3 for lowercase quirk)
     - '^@' and '^~' pass through untouched (handled later by PW_ / Parse_String)
  │
  ▼  Stage 4: Tokenization (Get_Token)
     - Delimiters: space (' ') and comma (',')
     - Quoted strings: "..." or '...'
     - Comments: ';' outside quotes terminates the line (tk_end_rec)
     - Keywords: case-insensitive binary search over the 88-keyword table
     - Labels: unquoted word ending in ':' (unless inside UPLOAD)
     - Words: any other unquoted non-delimiter sequence
```

> [!NOTE]
> Because Stage 2 (`$` substitution) runs **on the entire raw line before Stage 4 (tokenization)**:
> 1. Variables expand **even inside quoted strings** (`SEND "$PASSWORD^M"`, `IF "$0" = "YES" DONE`).
> 2. Variables expand **even inside comments** (`; checking $UNDEF` triggers Error 252 if `$UNDEF` is undefined!).
> 3. Variables can hold **entire keywords or command fragments** (`ASSIGN 0 "WAITFOR "` followed by `$0 "Password:"` executes `WAITFOR "Password:"`), and adjacent variables concatenate directly (`$QWKPATH$QWKFILE`).

### 3.1 Case Sensitivity

- **Keywords, labels, variable names, option flags, and `IF` string comparisons** are **case-insensitive**.
- **Quoted string contents** preserve their exact case for `SEND`, `DISPLAY`, `WRITE`, `ASSIGN`, `WRITEFILE`, etc.
- **`WAITFOR` and `WHEN` matching** are **case-insensitive by default** and become case-sensitive when `TURNON CASE` is active (`TURNOFF CASE` restores case-insensitivity).

### 3.2 Tokens & Quoting

| Token Kind | Syntax | Rules |
| --- | --- | --- |
| **Delimiter** | `' '` (space) or `','` (comma) | Outside quotes, spaces and commas are **interchangeable** separators (`BOX 1,1,80,24` ≡ `BOX 1 1 80 24`; `STRING A, B, C` ≡ `STRING A B C`). Tabs are expanded to spaces before tokenization. |
| **Comment** | `; ...` | Any `;` outside quotes ends the line immediately. Inside quotes, `;` is literal (e.g., `SEND "FIRST;LAST^M"`). |
| **String (`STRING`)** | `"..."` or `'...'` | Single and double quotes are interchangeable, must be matched, and **cannot** be backslash-escaped (`\` is a literal DOS path separator). To embed `"`, wrap in `'...'`; to embed `'`, wrap in `"..."`. Mixing quote styles on the same line (e.g. `IF '$4' = "2" EXSEC`) is valid. An empty string `""` / `''` is valid in `IF`, `ASSIGN`, and `PUSH`, but raises **Error 3 (`STRING length 0`)** in `SEND`, `WAITFOR`, `WHEN`, `DISPLAY`, `DISPLAYLN`, `WRITE`, `WRITELN`, `ATWRITE`, `DIAL`, `DOS`/`BIGDOS`. |
| **Word (`WORD`)** | Unquoted non-space/comma run | Self-delimiting token without spaces or commas (e.g., filenames `C:\AUTOEXEC.BAT`, numbers `1000`, variable targets `COUNT`, operators `<=`). |
| **Keyword (`KEYWORD`)** | Any of the 88 reserved words | Matched case-insensitively. Cannot be used as variable names or label targets (`Error 16`). |
| **Label (`LABEL`)** | `NAME:` | Any unquoted non-keyword word ending with `:`. A bare `:` raises **Error 255**. Labels must be the **first token on their own line** (only a `;` comment may follow on the same line). |

**Trailing tokens on a line:** Almost every command in QModem ends by setting `Last_Token.Token_Type := tk_end_rec`, meaning **extra tokens after a command's expected arguments are silently ignored** by the DOS runtime (unless a command specifically loops until `tk_end_rec`, such as `TURNON`, `TURNOFF`, `SETCOMM`, `STRING`, `DOWNLOAD A`, `UPLOAD`). For example, real-world scripts sometimes erroneously wrote `WAITFOR "prompt" LABEL` (intending a timeout label); DOS QModem silently ignored `LABEL`! A static validator should flag unexpected trailing tokens as a warning/error.

### 3.3 Escape Sequences (`^` and `$`)

QModem does **not** use `|` for CR or bare `~` for delay (those are Procomm/Telix conventions). QModem's exact escape sequences are:

| Sequence | Meaning | ASCII / Hex | Where Interpreted |
| --- | --- | --- | --- |
| `^@` | NUL | `0` / `0x00` | `PW_` & `Parse_String` (`SEND`, `DISPLAY*`, `NOTE`, `ATWRITE`, `WRITE*`, `WRITEFILE`, `WHEN` send) |
| `^A` – `^Z` | Ctrl-A through Ctrl-Z (`^C`=ETX `0x03`, `^G`=BEL `0x07`, `^H`=BS `0x08`, `^I`=TAB `0x09`, `^J`=LF `0x0A`, `^L`=FF `0x0C`, `^M`=CR `0x0D`, `^Q`=XON `0x11`, `^S`=XOFF `0x13`, `^Z`=EOF `0x1A`) | `1–26` / `0x01–0x1A` | Stage 3 (`Control_Substitute`, all lines) **and** `PW_` / `Parse_String` |
| `^[` | ESC (used in ANSI sequences, e.g., `"^[[1;31m"`) | `27` / `0x1B` | Stage 3 & `PW_` / `Parse_String` |
| `^\` | FS | `28` / `0x1C` | Stage 3 & `PW_` / `Parse_String` |
| `^]` | GS | `29` / `0x1D` | Stage 3 & `PW_` / `Parse_String` |
| `^^` | **Literal caret `^`** (NOTE: NOT RS `0x1E`!) | `94` / `0x5E` | Preserved as `^^` in Stage 3; collapsed to single `^` in `PW_` / `Parse_String` |
| `^_` | US | `31` / `0x1F` | Stage 3 & `PW_` / `Parse_String` |
| `^~` | **Half-second pause** (exact `Delay(600)` = 600 ms in 4.51 source; manual says 1/2 sec). Not transmitted. | *(delay)* | `PW_` (`SEND`, `DISPLAY*`, `NOTE`, `ATWRITE`, `WRITE*`, `WHEN` send) |
| `$$` | **Literal dollar sign `$`** | `36` / `0x24` | Stage 2 (`Parse_Substitute`, all lines) |
| `^` + other | Literal `^` followed by that character (e.g., `^1`, `^ `, trailing `^`) | `0x5E` + char | Stage 3 & `PW_` / `Parse_String` |

> [!WARNING]
> **QModem 4.51 Lowercase `^a`–`^z` Bug vs. Manual Spec:**
> The QModem 4.5 manual (p. 200) explicitly states *"Control characters are case-insensitive: `^C` is the same as `^c`."* However, in `SCRIPTS.PAS` (`Control_Substitute`, line 900), QModem 4.51 checks `If Upcase(Temp[x+1]) in ['A'..'_']` and then computes `Chr(Ord(temp[x+1]) - 64)` **without** calling `UpCase`, causing lowercase `^m` (`Ord('m')=109`) to become `'-'` (`45`) instead of CR (`13`)! Meanwhile, `PW_` in `QDIAL.PAS` *does* call `UpCase`.
> - **Script authors:** Always write uppercase `^M`, `^J`, `^C`, `^[`.
> - **Implementers (`bbsterm`):** Honor the documented case-insensitive behavior (`UpCase`), and emit a portability warning in the validator when lowercase `^a`–`^z` is encountered.

---

## 4. Variables, Data Model & Stack

### 4.1 Untyped Variable Model

- Variables have **no declared type**. Every variable holds a string (documented limit: **64 characters**; Pascal storage allows up to 255 bytes, but `IF` truncates both operands to `String[64]`).
- Numeric commands (`INCR`, `DECR`, `DELAY`, `PAUSE`, `TIMEOUT`, `BEEP`, `GOTOXY`, `COLOR*`, `BOX`, `WINDOW`, `FKEY`, `EGA`, `GET*` count) interpret the string as an integer (`0–32767` for unsigned/positive `EXPNUM` operands; `IF` parses signed 32-bit `LongInt`).
- **Reading vs. Writing:**
  - **Reading (substitution):** Prefix with `$` (e.g., `$0`, `$NAME`, `$COUNT`).
  - **Writing (target operand):** **Omit** `$` in `ASSIGN`, `STRING`, `INCR`, `DECR`, `POP`, `GET`, `GETR`, `GETN`, `GETNR`, `GETX`, `INKEY`, `READFILE` (e.g., `ASSIGN COUNT 0`, `INCR COUNT`, `GET NAME 20`).

### 4.2 Pre-Defined Positional / Scratch Variables (`$0`–`$9`)

- Ten variables named `0` through `9` are always pre-defined before line 1 executes.
- They receive optional arguments passed when invoking the script (via `Alt-F` parameter prompt, F-key macro, or `SCRIPT file.scr "arg0 arg1 ..."`).
  - Parameter tokenization splits on spaces/commas; quoted parameters keep their quotes in `$0`–`$9`; literal `$` in parameters is escaped.
- They may be freely overwritten with `ASSIGN`, `GET*`, `INKEY`, `INCR`, `DECR`, `POP`, or `READFILE`.
- Calling a child script via `SCRIPT` with a parameter string overwrites `$0`–`$9` (they are global, not locally scoped!).

### 4.3 User-Defined Variables (`STRING`)

- Declared with `STRING var1 [var2 ...]` before first use.
- **Capacity:** Up to **60** user-defined variables (`Max_Script_Strings_Set = 70`, which includes the 10 built-in `0`–`9`).
- **Naming:** Case-insensitive; should start with a letter; cannot be a reserved keyword (`Error 16`).
- **Initialization:** Newly declared variables start as empty string (`""`).
- **Persistence:** All variables are **global** across `GOSUB` and nested `SCRIPT` calls until the top-level script terminates.

> [!CAUTION]
> **Critical Prefix-Matching Rule in `$` Substitution:**
> In `Check_for_Substitutions` (`SCRIPTS.PAS` lines 840–856), QModem resolves `$name` by checking built-in system variables first, then scanning `Script_Strings[1..Script_Strings_Set]` **in declaration order** using a **prefix match** (`Copy(line, x+1, Length(Name)) = Name`)!
> 1. **Declare longer prefixes first:** If you need variables `A`, `AA`, and `AAA`, you **must** declare `STRING AAA AA A`. If `A` is declared first, `$AAA` expands `$A` followed by literal `AA`.
> 2. **Never start a variable name with a digit or system variable name:** Because `0`–`9` are registered at indices 1–10 and system variables are checked first, `$10` always resolves as `$1` + `0`, and `$TIME2` always resolves as `$TIME` + `2`.
> 3. **Safe re-substitution:** Values stored via `ASSIGN`, `GET*`, `INKEY`, and `READFILE` pass through `ExpandScr`, which internally prefixes any literal `'`, `"`, `$`, or `#255` with `#255`. Thus, user input containing `$FOO` or `"` will **not** be re-expanded as a variable or break surrounding quotes!

### 4.4 Built-In System Variables (Read-Only)

All 23 QModem 4.5x built-in system variables (checked in exact source order in `SCRIPTS.PAS`; read-only — cannot be targets of `ASSIGN`/`GET*`/`INKEY`):

#### Condition Macros (for `IF` statements)
| Variable | Expansion when True | Expansion when False | Semantics |
| --- | --- | --- | --- |
| `$ONLINE` | `"0" = "0"` | `"0" = "1"` | Carrier Detect / active connection is up. |
| `$OFFLINE` | `"0" = "0"` | `"0" = "1"` | Carrier Detect / active connection is down. |
| `$SUCCESS` | `"0" = "0"` | `"0" = "1"` | Last eligible operation succeeded. |
| `$FAIL` | `"0" = "0"` | `"0" = "1"` | Last eligible operation failed. |
| `$INKEY` *(undocumented in 4.5 manual; verified in 4.51 source)* | `"1" = "1"` | `"1" = "0"` | A local keypress is waiting or type-ahead buffer is non-empty. |

**Exact list of commands that set `$SUCCESS` / `$FAIL`** (verified across all `.PAS` files):
- `UPLOAD` / `UPLD` (`True` on successful transfer, `False` on abort/error)
- `DOWNLOAD` / `DOWNLD` (`True` on successful transfer, `False` on abort/error)
- `CHDIR` (`True` on valid directory, `False` on error)
- `DRIVE` (`True` on valid drive, `False` on error)
- `HANGUP` (`Script_success := Not Online`)
- *(Note: The 4.5 manual also mentions `EXIST` setting `$SUCCESS`/`$FAIL`, though `SCRIPTS4.PAS:641` only jumps directly without modifying `Script_success`. For safety, do not rely on `$SUCCESS` after `EXIST`; use its target label.)*

#### Environment & Screen Variables
| Variable | Value | Example |
| --- | --- | --- |
| `$DATE` | Current system date formatted per QModem Date Mask (default `MM-DD-YY` or `MM/DD/YY`) | `12-25-92` |
| `$TIME` | Current system time formatted per QModem Time Mask (default 24-hr `HH:MM:SS`) | `14:30:05` |
| `$ATTR` | Current screen color attribute byte (`0–255`, decimal string) | `7` |
| `$WHEREX` | Current cursor column (`1`-based, within active logical window) | `1` |
| `$WHEREY` | Current cursor row (`1`-based, within active logical window) | `12` |
| `$LAST_ROW` | Last usable screen row excluding status line (e.g., `24` on 80×25) | `24` |
| `$LAST_COL` | Screen width in columns (e.g., `80`) | `80` |
| `$DLPATH` | Configured Download directory path | `C:\QMODEM\DOWN\` |
| `$ULPATH` | Configured Upload directory path | `C:\QMODEM\UP\` |
| `$SCPATH` | Configured Script directory path | `C:\QMODEM\SCRIPTS\` |

#### Connection / Phonebook Variables (populated by `DIAL` or Linked Script)
| Variable | Value | Example |
| --- | --- | --- |
| `$BOARD` | Directory entry BBS name (up to 34 chars) | `Mustang Software HQ!` |
| `$NUMBER` | Directory entry phone number (or host:port in `bbsterm`) | `1-805-395-0650` |
| `$PASSWORD` | Directory entry password field | `MySecret` |
| `$SCRIPT` | Linked script filename | `MSI.SCR` |
| `$PROTOCOL` | Default transfer protocol letter for the entry | `Z` |
| `$SPEED` | Serial baud rate string | `19200` |
| `$COM` | `Databits-Parity-Stopbits` | `8-N-1` |
| `$NOTEFILE` | Full path to attached note file for the entry | `C:\QMODEM\NOTES\0001.NTE` |

#### QmodemPro 1.5x DOS Extension System Variables (verified in `QMPRO.OVR`)
`$GETMAIL`, `$SENDMAIL`, `$QWKPATH`, `$REPPATH`, `$USERID`, `$MEMO`, `$KEYFILE`, `$PACKET`.

### 4.5 Value Stack (`PUSH` / `POP`)

- LIFO string stack shared across the script session.
- **Capacity:** `Max_Push_Pops = 40` in QModem 4.51 (`INITIAL.PAS:530`; manual p. 241 says 60, while error list p. 263 correctly says 40).
- Pushing onto a full stack raises **Error 185 (`Too many PUSHes`)**.
- Popping an empty stack sets the destination variable to empty string `""` (no error).

---

## 5. Complete Command Reference

Parameter notation used below:
- `STRING` — Quoted string token (`"..."` or `'...'`).
- `WORD` — Unquoted token (no spaces/commas).
- `WORD|STRING` — Either a `WORD` or a `STRING`.
- `EXPNUM` — Non-negative integer `WORD` (literal or `$var` expanding to integer `0–32767`).
- `VAR` — Unquoted variable name **without** leading `$` (either `0`–`9` or declared via `STRING`).
- `LABEL` — Target label name (colon optional on reference, omitted by convention; `WHEN` requires no colon).
- `[...]` — Optional parameter. `A|B` — Mutually exclusive choices.

---

### 5.1 Remote I/O, Prompt Matching & Background Triggers

#### `SEND`
```qmodem
SEND STRING [PACE=ms]
```
- **Function:** Transmits `STRING` to the remote connection (`Parse_Write_Modem`).
- **Escapes:** Full `PW_` escape support (`^M`, `^J`, `^C`, `^[`, `^@`, `^^`, and `^~` = 600 ms pause).
- **Local echo:** Echoes to local screen only if `ECHO` (`TURNON ECHO` / half-duplex) is enabled.
- **Optional `PACE=ms`** *(verified in `SCRIPTS4.PAS:1007` and QuickLearn `KEY.PAS:637`; omitted from 4.5 manual)*: Inserts a delay of `ms` milliseconds (`0–65535`) before the first byte and after every byte transmitted. Invalid keyword or non-numeric value raises **Error 54 (`Invalid SEND keyword`)**.
- **Side effect:** Resets the receive matching counter `ScriptCount := 0` so subsequent `WAITFOR` will not match stale bytes received prior to `SEND`.
- **Errors:** Error 4 (`STRING expected`), Error 3 (`STRING length 0`), Error 54 (`Invalid SEND keyword`).

#### `WAITFOR`
```qmodem
WAITFOR STRING
```
- **Function:** Suspends script execution until `STRING` appears in the incoming remote byte stream, or until the active `TIMEOUT` expires.
- **Matching semantics:**
  - Resets `ScriptCount := 0` upon entry (only matches bytes arriving *after* `WAITFOR` starts; does **not** match bytes already buffered before `WAITFOR` began).
  - Case-insensitive by default (`TURNOFF CASE`); case-sensitive if `TURNON CASE` is active.
  - If `TURNOFF 8_BIT` (7-bit mode), bit 7 is masked (`byte & 0x7F`) before comparison.
  - While waiting, incoming remote bytes are still processed/displayed on the terminal, active `WHEN` triggers are evaluated on every byte, and local user keystrokes (other than `ESC`) are forwarded to the remote host.
- **Timeout behavior:** Uses the duration (in seconds) and optional jump label set by the most recent `TIMEOUT` command (default: **60 seconds**, no label).
  - If a timeout label is set: jumps (`GOTO`) to that label.
  - If no timeout label is set: displays a `"Script Timeout"` error box for 2 seconds and **halts the script**.
- **Errors:** Error 4 (`STRING expected`), Error 3 (`STRING length 0`), Error 20 (`LABEL not found` if timeout label does not exist when timeout fires).

#### `TIMEOUT`
```qmodem
TIMEOUT EXPNUM [LABEL]
```
- **Function:** Sets the timeout duration (in **seconds**) and optional timeout branch label for all subsequent `WAITFOR` commands.
- **Defaults:** Initialized to `60` seconds and `""` (halt on timeout) when script execution starts.
- **Persistence:** Persists until another `TIMEOUT` command is executed. Calling `TIMEOUT 30` without a label clears any previously set timeout label (restoring halt-on-timeout).
- **Note:** `TIMEOUT` does **not** validate that `LABEL` exists until a timeout actually occurs (static validators should check it at lint time!).
- **Errors:** Error 7 (`INTEGER expected`).

#### `WHEN`
```qmodem
WHEN STRING1 STRING2      ; Type 1: send STRING2 when STRING1 is received
WHEN STRING1 LABEL        ; Type 2: jump to LABEL when STRING1 is received
WHEN                      ; Type 3: clear ALL active WHEN triggers
```
- **Function:** Registers (or clears) background pattern triggers evaluated **exclusively while a `WAITFOR` command is actively executing**.
- **Behavior when matched:**
  - Checked on every incoming byte inside `WAITFOR` **before** checking the `WAITFOR` string itself, in registration order (first match wins).
  - **Type 1 (`WHEN "recv" "send"`):** Transmits `STRING2` via `Parse_Write_Modem` (supports `^M`, `^~`, etc.), resets `ScriptCount := 0`, and **continues waiting** in the same `WAITFOR` loop. *(Note: does NOT reset the `WAITFOR` timeout clock.)*
  - **Type 2 (`WHEN "recv" LABEL`):** Immediately exits `WAITFOR` and jumps (`GOTO`) to `LABEL`. Active `WHEN` triggers remain registered until cleared by bare `WHEN`!
  - **Type 3 (`WHEN`):** Removes all active `WHEN` triggers.
- **Capacity:** Up to **30** concurrent `WHEN` entries in QModem 4.51/4.52 (`Max_Whens = 30`; manual states 10, which was the 4.2 limit). Exceeding the limit raises **Error 90 (`Too many WHEN's defined`)**.
- **Quirks verified from source (`SCRIPTS5.PAS:656`, `SCRIPTS4.PAS:847`):**
  1. `Recv_String_LastChar` is cached using the current `CaseSensitive` state **at the time `WHEN` is executed**. Always run `TURNON CASE` / `TURNOFF CASE` *before* registering `WHEN` triggers.
  2. Type 2 `LABEL` must be a `WORD` (no trailing colon) and cannot be a keyword (`Error 16`).
- **Errors:** Error 3 (`STRING length 0`), Error 4 (`STRING expected`), Error 16 (`Target LABEL cannot be a KEYWORD`), Error 90 (`Too many WHEN's defined`).

#### `WRITE` / `WRITELN`
```qmodem
WRITE STRING
WRITELN STRING
```
- **Function:** Sends `STRING` to **both** the remote connection (if online) **and** the local screen. `WRITELN` appends `^M^J` (CR+LF); `WRITE` does not.
- **Typical use:** Host-mode / mini-BBS scripts prompting a remote caller while mirroring the prompt locally.
- **Errors:** Error 4 (`STRING expected`), Error 3 (`STRING length 0`).

#### `FLUSH`
```qmodem
FLUSH KBD|COM|ALL
```
- **Function:** Discards pending unread bytes in the local keyboard/type-ahead buffer (`KBD`), the remote receive buffer (`COM`), or both (`ALL`).
- **Errors:** Error 80 (`FLUSH keyword not KBD, COM or ALL`).

#### `BREAK`
```qmodem
BREAK
```
- **Function:** Sends a serial UART BREAK signal (~1.5 s or configured break duration). Equivalent to `Ctrl-End`.

---

### 5.2 Local & Remote Input

QModem provides six input commands differing in **input source**, **echo destination**, and **termination rule**:

| Command | Syntax | Input Source | Local Screen Echo | Remote (COM) Echo | Terminated By | `TURNON ONLINE` -> `_OFFLINE_`? |
| --- | --- | --- | --- | --- | --- | --- |
| `GET` | `GET VAR EXPNUM` | Local KBD only | Yes | No *(see note below!)* | Enter (`CR`/`LF`) | Yes |
| `GETN` | `GETN VAR EXPNUM` | Local KBD only | Yes | No | Enter (`CR`/`LF`) | Yes |
| `GETR` | `GETR VAR EXPNUM` | Local KBD **or** Remote | Yes | **Yes** (echoes input + CRLF on Enter) | Enter (`CR`/`LF`) | Yes |
| `GETNR` | `GETNR VAR EXPNUM` | Local KBD **or** Remote | Yes | No | Enter (`CR`/`LF`) | Yes |
| `GETX` | `GETX VAR EXPNUM CHAR` | Local KBD **or** Remote | Yes | No | `CHAR`, `EXPNUM` chars reached, **or** Enter | Yes |
| `INKEY` | `INKEY VAR` | Local KBD **or** Remote | No | No | First single character | Yes |

> [!NOTE]
> **Source vs. Manual Discrepancy on `GET`:** The 4.5 manual (p. 226) claims `GET` echoes to both screen and COM port. However, in `SCRIPTS.PAS:413` and `SCRIPTS5.PAS:473`, `GET` calls `Get_and_Execute_Get(Trans=False, Resend=True)`, and the remote write guard is `If Trans And Resend Then Write_Byte(...)` — so `GET` and `GETN` actually behave identically (local keyboard -> local screen only), while `GETR` (`Trans=True, Resend=True`) reads KBD+COM and echoes back to COM, and `GETNR` (`Trans=True, Resend=False`) reads KBD+COM without echoing back to COM!

- **Details for `GET`, `GETN`, `GETR`, `GETNR`:**
  - `EXPNUM` is the maximum number of characters accepted (extra characters beyond `EXPNUM` are ignored until Enter is pressed).
  - Supports Backspace (`0x08` / `0x7F`) editing before Enter.
  - Stored value is passed through `ExpandScr` so embedded quotes/`$` are safely escaped.
- **Details for `GETX`:**
  - `CHAR` is a `WORD` or `STRING`; its first character (`Str_Value[1]`) is the delimiter character (e.g., `GETX 0 4 )` or `GETX 0 10 ","`).
  - Does **not** include the terminating `CHAR` or `CR`/`LF` in `VAR`.
  - Terminates immediately once `EXPNUM` characters are read, `CHAR` is seen, or `CR`/`LF` is seen.
- **Details for `INKEY`:**
  - Blocks until a single non-NUL character arrives from either the remote connection or the local keyboard, storing that 1-character string in `VAR`.
- **`TURNON ONLINE` disconnect protection:**
  - If `TURNON ONLINE` is active and carrier/connection drops during any `GET*` or `INKEY`, the command aborts immediately and stores the exact sentinel string `_OFFLINE_` in `VAR`.
- **Errors:** Error 120 (`STRING VARIABLE expected`), Error 7 (`INTEGER expected`), Error 17 (`WORD or STRING expected` for `GETX` delimiter).

---

### 5.3 Control Flow & Subroutines

#### `GOTO`
```qmodem
GOTO LABEL
```
- **Function:** Unconditionally transfers execution to `LABEL:` in the current script file.
- **Errors:** Error 16 (`Target LABEL cannot be a KEYWORD`), Error 2 (`WORD or LABEL expected`), Error 20 (`LABEL not found`).

#### `GOSUB`
```qmodem
GOSUB LABEL
```
- **Function:** Pushes the current script file and byte offset onto the call stack and jumps to `LABEL:` in the current script. Execution resumes on the line after `GOSUB` when `RETURN` is executed.
- **Nesting limit:** Shares a single stack of **20 levels** (`Max_Script_Stack = 20` in `INITIAL.PAS:527`; manual states 20 under `GOSUB` and 40 under `SCRIPT`) with nested `SCRIPT` calls. Exceeding it raises **Error 100 (`SCRIPT/GOSUB nested too deep`)**.
- **Errors:** Error 16, Error 2, Error 20, Error 100.

#### `SCRIPT`
```qmodem
SCRIPT FILENAME [PARAMSTRING]
```
- **Function:** Invokes another `.SCR` file as a subroutine (pushing the caller onto the shared 20-level call stack). When the called script executes `RETURN`, control returns to the line following `SCRIPT` in the calling script. (If the called script hits `EXIT`, the entire script session terminates; if it hits EOF without `RETURN`, execution terminates!)
- **Parameters:** Optional `PARAMSTRING` (must be a `STRING`, e.g., `SCRIPT LOGIN.SCR "alice secret"`) populates `$0`–`$9` before the child script runs. If omitted, `Script_Parm_Line` is empty and existing `$0`–`$9` values remain unchanged.
- **Filename resolution:** Searches `$SCPATH` if no directory is given; appends `.SCR` if no extension is given.
- **Errors:** Error 5 (`WORD expected`), Error 10 (`SCRIPT Filename not found`), Error 100 (`SCRIPT/GOSUB nested too deep`), Error 230 (`ERROR Opening Script File`).

#### `RETURN`
```qmodem
RETURN
```
- **Function:** Pops the top frame from the `GOSUB`/`SCRIPT` stack and resumes execution at the saved line.
- If the stack is empty (top-level script), `RETURN` terminates scripting (like `EXIT`).
- **Errors:** Error 12 (`RETURN SCRIPT Filename not found` if the calling script file was deleted/moved while the child ran).

#### `IF`
```qmodem
IF OPERAND1 OP OPERAND2 LABEL    ; Type 1: relational comparison
IF CONDITION LABEL               ; Type 2: built-in condition macro
```
- **Valid `OP` operators (Type 1):** `=` (equal), `<>` (not equal), `<` (less than), `>` (greater than), `<=` (less or equal), `>=` (greater or equal).
- **Valid `CONDITION` macros (Type 2):** `$ONLINE`, `$OFFLINE`, `$SUCCESS`, `$FAIL`, `$INKEY`. (Under the hood, Stage 2 expands e.g. `$ONLINE` to `"0" = "0"` or `"0" = "1"`, so Type 2 is literally parsed by Type 1!)
- **Comparison semantics:**
  1. Both `OPERAND1` and `OPERAND2` (`WORD` or `STRING`, max 64 chars) are converted to **UPPERCASE**.
  2. If `Trim(OPERAND1)` and `Trim(OPERAND2)` **both** parse as signed 32-bit integers (`LongInt`), a **numeric comparison** is performed (e.g., `"10" > "2"` is **True**, `"05" = "5"` is **True**).
  3. Otherwise, a **case-insensitive ASCII lexicographical comparison** is performed.
  4. If the test is **True**, execution jumps (`GOTO`) to `LABEL`. If **False**, execution falls through to the next line.
- **No `ELSE` / `ENDIF`:** Classic QModem has no structured `ELSE` or `ENDIF` blocks—branching is strictly `IF <cond> <label>` + `GOTO`.
- **Quoting rule (`Pad_If` quirk):** In `SCRIPTS4.PAS:318`, `Pad_If` inserts a trailing space inside each quoted operand so empty strings `""` don't confuse older tokenizers. Always quote **both** sides consistently (`IF "$0" = "YES" OK` or `IF "$0" = "" EMPTY`) rather than mixing quoted and unquoted operands!
- **Errors:** Error 17 (`WORD or STRING expected`), Error 170 (`Invalid IF Opcode`), Error 2 (`WORD or LABEL expected`), Error 20 (`LABEL not found`).

#### `EXIST`
```qmodem
EXIST FILENAME LABEL
```
- **Function:** Tests whether `FILENAME` (unquoted `WORD`; DOS wildcards `*` and `?` supported) exists on disk. If at least one match exists, jumps (`GOTO`) to `LABEL`; otherwise falls through to the next line.
- **Errors:** Error 5 (`WORD expected`), Error 2 (`WORD or LABEL expected`), Error 20 (`LABEL not found`).

#### `EXIT`
```qmodem
EXIT
```
- **Function:** Unconditionally halts script execution (unwinding any nested `SCRIPT`/`GOSUB` stack, closing any open `OPENFILE` handle, and restoring any un-popped `GETSCR` screens) and returns QModem to interactive terminal mode.

#### `SYSTEM`
```qmodem
SYSTEM X|Y
```
- **Function:** Halts the script and exits QModem completely back to DOS / the host shell.
  - `X` — Exit leaving DTR high (stay connected if possible).
  - `Y` — Exit dropping DTR (hang up / disconnect).
- **Errors:** Error 5 (`WORD expected`), Error 110 (`SYSTEM parameter not "Y" or "X"`).

---

### 5.4 Variables, Arithmetic & Stack

#### `STRING`
```qmodem
STRING NAME1 [NAME2 ...]
```
- **Function:** Declares one or more user-defined string variables (up to 60 user variables total). Names are separated by spaces or commas.
- **Errors:** Error 16 (`Target LABEL cannot be a KEYWORD` — triggered if a variable name is a keyword), Error 186 (`Insufficient space for String`).
- **Silent limit:** Once 60 user variables (70 total) are declared, additional `STRING` declarations are silently ignored.

#### `ASSIGN`
```qmodem
ASSIGN VAR WORD|STRING
```
- **Function:** Assigns the value of `WORD` or `STRING` to `VAR` (omit `$` on `VAR`). The value is passed through `ExpandScr` so literal quotes and `$` are safely preserved on future substitutions.
- **Errors:** Error 5 (`WORD expected`), Error 131 (`STRING not defined`), Error 17 (`WORD or STRING expected`).

#### `INCR` / `DECR`
```qmodem
INCR VAR
DECR VAR
```
- **Function:** Increments (`+1`) or decrements (`-1`) the integer value stored in `VAR`.
- **Exact range & wraparound (`SCRIPTS5.PAS:944–952`):**
  - `INCR`: if `val < 32767` then `val + 1`, else wraps to `0`.
  - `DECR`: if `val > 0` then `val - 1`, else wraps to `32767`. *(Note: the 4.5 manual p. 217 states `DECR 0` causes an error, but the actual 4.51 Pascal engine wraps `0` to `32767`.)*
- **Errors:** Error 5 (`WORD expected`), Error 131 (`STRING not defined`), Error 190 (`INTEGER value required for INCR or DECR`).

#### `PUSH` / `POP`
```qmodem
PUSH WORD|STRING
POP VAR
```
- **Function:** Pushes a string value onto the LIFO stack (`PUSH`) or pops the top value into `VAR` (`POP`). Popping an empty stack assigns `""` to `VAR`.
- **Capacity:** 40 items (`Max_Push_Pops = 40`).
- **Errors:** `PUSH`: Error 17, Error 185 (`Too many PUSHes`). `POP`: Error 5, Error 120 (`STRING VARIABLE expected`).

---

### 5.5 Timing & Scheduling

#### `DELAY`
```qmodem
DELAY EXPNUM
```
- **Function:** Pauses execution for `EXPNUM` **milliseconds** (`1000` = 1 second).
- **I/O behavior:** **Blocking** — incoming remote characters are not processed or displayed during `DELAY` (though they accumulate in the receive buffer).
- **Errors:** Error 7 (`INTEGER expected`).

#### `PAUSE`
```qmodem
PAUSE EXPNUM
```
- **Function:** Pauses execution for `EXPNUM` **milliseconds** (`1000` = 1 second; values `< 10` fall back to `DELAY`).
- **I/O behavior:** **Non-blocking** — continues reading and displaying incoming remote bytes, handling local keyboard `ESC` abort/type-ahead, and managing flow control while waiting. (Does *not* evaluate `WHEN` triggers.)
- **Errors:** Error 7 (`INTEGER expected`).

#### `WAITUNTIL`
```qmodem
WAITUNTIL TIMEWORD
```
- **Function:** Suspends script execution until the system clock formatted with the active Time Mask (`$TIME`, default `HH:MM:SS` 24-hour, e.g., `04:00:00`) equals `TIMEWORD` (exact string equality). Checks every ~150 ms and allows `ESC` abort.
- **Errors:** Error 5 (`WORD expected`).

---

### 5.6 Screen, Windowing & Display

#### `DISPLAY` / `DISPLAYLN`
```qmodem
DISPLAY STRING
DISPLAYLN STRING
```
- **Function:** Prints `STRING` to the **local screen only** (never sent to the remote host) at the current cursor position in the current color, bounded by the active `WINDOW`/`BOX`. `DISPLAYLN` appends `CR+LF`; `DISPLAY` leaves the cursor after the last character. Supports `PW_` escapes (`^M`, `^[`, `^^`, `^~`).
- **Errors:** Error 4 (`STRING expected`), Error 3 (`STRING length 0`).

#### `NOTE`
```qmodem
NOTE unquoted text up to end of line or semicolon
```
- **Function:** Displays unquoted text on the local screen **and** writes it to the active `CAPTURE` file (if open). If cursor column > 1, outputs a leading newline first; always outputs a trailing newline.
- **Lexical rule:** NOT a comment! Everything after `"NOTE "` up to `;` or end-of-line is trimmed and displayed (still subject to `$` variable and `^` control-char expansion!).

#### `ATWRITE`
```qmodem
ATWRITE COL ROW ATTR STRING
```
- **Function:** Displays `STRING` at physical screen coordinates `(COL, ROW)` (`1`-based) using color attribute `ATTR` (`0–255`), **ignoring** any active `WINDOW`/`BOX` clipping, then restores the previous window and color attribute.
- **Errors:** Error 7 (`INTEGER expected`), Error 13 (`Off Screen Coordinates` if `COL > Last_Col` or `ROW > Last_Row`), Error 3 (`STRING length 0` / expected).

#### `CLRSCR`
```qmodem
CLRSCR
```
- **Function:** Clears the active logical screen (`WINDOW`/`BOX`), or the full screen if no window is active, and homes the cursor to `(1, 1)`.

#### `GOTOXY`
```qmodem
GOTOXY COL ROW
```
- **Function:** Moves the cursor to `(COL, ROW)` (`1`-based) within the active logical window. Out-of-bounds coordinates are ignored by `TpCrt.GotoXY`.
- **Errors:** Error 7 (`INTEGER expected`).

#### `COLOR` / `COLORFG` / `COLORBG`
```qmodem
COLOR ATTR        ; 0..255: FG + (16 * BG) + (128 if blink)
COLORFG FG        ; 0..31:  0..15 normal/bright, +16 for blink
COLORBG BG        ; 0..7:   standard background colors
```
- **IBM CGA/VGA Color Palette:**

| Value | Color | Value (+8) | Bright Color (FG only) |
| --- | --- | --- | --- |
| `0` | Black | `8` | Dark Gray |
| `1` | Blue | `9` | Light Blue |
| `2` | Green | `10` | Light Green |
| `3` | Cyan | `11` | Light Cyan |
| `4` | Red | `12` | Light Red |
| `5` | Magenta | `13` | Light Magenta |
| `6` | Brown | `14` | Yellow |
| `7` | Light Gray | `15` | White |

- Values outside the valid range (`>255`, `>31`, `>7`) are silently ignored by the 4.51 engine (validators should warn/error).

#### `WINDOW` / `BOX`
```qmodem
WINDOW C1 R1 C2 R2
BOX C1 R1 C2 R2
```
- **Function:** Defines a logical screen window from upper-left `(C1, R1)` to lower-right `(C2, R2)` (`1`-based; requires `C1 < C2 <= 80`, `R1 < R2 <= 60`).
  - `WINDOW` sets the clipping region and homes the cursor to `(1, 1)` inside it.
  - `BOX` draws a border frame around `(C1, R1, C2, R2)` in the current color and sets the logical window to the interior `(C1+1, R1+1, C2-1, R2-1)`.
- Subsequent `DISPLAY`, `DISPLAYLN`, `CLRSCR`, `GOTOXY` operate relative to this logical window. Reset to full screen with `WINDOW 1 1 80 24` (or `WINDOW 1 1 $LAST_COL $LAST_ROW`).

#### `GETSCR` / `PUTSCR`
```qmodem
GETSCR
PUTSCR
```
- **Function:** Saves (`GETSCR`) and restores (`PUTSCR`) the entire physical screen contents on a LIFO screen stack (max **3 levels** deep; 4th `GETSCR` raises **Error 180 (`GETSCR Nested too deep`)**). Any un-popped screens are automatically restored when the script exits.

#### `EGA`
```qmodem
EGA 25|43|50
```
- **Function:** Switches EGA/VGA text mode to 25 lines or 43/50 lines and clears the screen. Any value other than `25`, `43`, or `50` raises **Error 200 (`EGA/VGA value must be 25, 43 or 50`)**.

#### `BEEP`
```qmodem
BEEP FREQ
```
- **Function:** Sounds the PC speaker at `FREQ` Hz for 150 ms (`Sound(x); Delay(150); NoSound;`).
- **Errors:** Error 7 (`INTEGER expected`).

---

### 5.7 Connection, Modem & Terminal Settings

#### `DIAL`
```qmodem
DIAL STRING
```
- **Function:** Tags and dials one or more entries from the dialing directory (`.FON`) using **Tag Multiple** syntax:
  - Entry numbers: `DIAL "1"` or `DIAL "1 22 23 40"`
  - Text match (searches Name, Number, and Attached Note; case-insensitive): `DIAL "TMustang"` or `DIAL "T319 TV9600"`
  - Prefix/suffix modifiers (`A`–`J`): `DIAL "PA1B PA2"`
  - QmodemPro 1.5x DOS extension: `DIAL "GROUP=QWK Mail Runs"`
- **Behavior:** Retries until a connection is made (or user aborts). Linked scripts attached to the dialed directory entry are **not** executed when called from `DIAL` inside a script (except in QmodemPro Continuous Dial groups). Populates `$BOARD`, `$NUMBER`, `$PASSWORD`, `$SCRIPT`, `$PROTOCOL`, `$SPEED`, `$COM`, `$NOTEFILE`.
- **Single-attempt manual dialing:** Classic scripts also dial directly via `SEND "ATDT 555-1234^M"` + `WAITFOR "CONNECT"`.
- **Errors:** Error 4 (`STRING expected`), Error 3 (`STRING length 0`).

#### `HANGUP`
```qmodem
HANGUP
```
- **Function:** Disconnects the active session (drops DTR or sends configured hangup sequence). Sets `Script_success := Not Online` (`$SUCCESS` / `$FAIL`).

#### `SETCOMM`
```qmodem
SETCOMM PARAM [PARAM ...]
```
- **Function:** Changes serial port parameters. At least one parameter required; any order allowed:
  - **Baud:** `110`, `300`, `1200`, `2400`, `4800`, `9600`, `19200`, `38400`, `57600`, `115200`
  - **Parity:** `NONE`, `EVEN`, `ODD`, `MARK`, `SPACE`
  - **Data bits:** `7`, `8`
  - **Stop bits:** `1`, `2`
- **Errors:** Error 9 (`SETCOMM Keyword(s) expected`).

#### `PORT`
```qmodem
PORT COM1..COM8 | ISI1..ISI8
```
- **Function:** Switches active serial port. *(Note: The 4.5 manual p. 242 shows `PORT 1` / `PORT 2`, whereas the 4.51 source `SCRIPTS5.PAS:267` strictly expects a 4-character token `COM1`..`COM8` or `ISI1`..`ISI8` and raises Error 160 otherwise!)*
- **Errors:** Error 160 (`PORT selection invalid`).

#### `GRAPHICS`
```qmodem
GRAPHICS TTY|ANSI|VT100|TVI925|DEBUG_A|DEBUG_H|AVATAR
```
- **Function:** Switches terminal emulation mode (`EMULS.PAS:27`) and clears the screen.
- **Errors:** Error 31 (`GRAPHICS Keyword not found`).

#### `TURNON` / `TURNOFF`
```qmodem
TURNON FLAG [FLAG ...]
TURNOFF FLAG [FLAG ...]
```
- **Function:** Enables or disables one or more QModem operating toggles (persists after script exits). Multiple flags may be listed on one line.

| Flag Keyword | `TURNON` | `TURNOFF` | Function |
| --- | :---: | :---: | --- |
| `8_BIT` | Yes | Yes | 8-bit clean data path (`OFF` strips high bit `& 0x7F`) |
| `BS_DEL` | Yes | Yes | Backspace/DEL swap (`ON`: BS sends `0x7F`; `OFF`: BS sends `0x08`) |
| `CAPTURE` | **No** | **Yes** | Closes the active session capture file (open with `CAPTURE <file>`) |
| `CASE` | Yes | Yes | Case sensitivity for `WAITFOR` and `WHEN` (default: `OFF`) |
| `DOORWAY` *(source 4.51/4.52)* | Yes | Yes | Doorway mode (passes extended PC scan codes directly to BBS) |
| `ECHO` | Yes | Yes | Local echo / half-duplex mode |
| `LINEFEED` | Yes | Yes | Auto-add LF after incoming CR |
| `LOG` | **No** | **Yes** | Closes the active activity log file (open with `LOG <file>`) |
| `MUSIC` | Yes | Yes | ANSI music playback |
| `NOISE` | Yes | Yes | Audio beeps/bells |
| `ONLINE` | Yes | Yes | Carrier-loss check during `GET*` and `INKEY` (returns `_OFFLINE_` on drop; default: `OFF`) |
| `PRINT` | Yes | Yes | Echo terminal output to printer (`PRN`) |
| `SCROLL` | Yes | Yes | Save lines to scrollback buffer |
| `SPLIT` | Yes | Yes | Split-screen chat mode |
| `STATUSLN` *(source 4.51/4.52)* | Yes | Yes | Show/hide bottom status line (`Alt--`) |
| `XON/XOFF` | Yes | Yes | Software `^S`/`^Q` flow control |

- **Errors:** Error 30 (`TURNON Keyword(s) not found`), Error 40 (`TURNOFF Keywords(s) not found`).

#### `HOST`
```qmodem
HOST SINGLE|REPEAT
```
- **Function:** Enters QModem's built-in mini-BBS Host Mode (`SINGLE` = handle one caller then resume script; `REPEAT` = run continuously until stopped). Omitted in `GG`/Lite builds.
- **Errors:** Error 5 (`WORD expected`), Error 182 (`SINGLE or REPEAT parameter expected`).

---

### 5.8 Session Capture, Logging & Text File I/O

#### `CAPTURE`
```qmodem
CAPTURE FILENAME
```
- **Function:** Opens `FILENAME` (`WORD`) in append mode to record all incoming terminal session data (and `NOTE` messages). Close with `TURNOFF CAPTURE`.
- **Errors:** Error 50 (`CAPTURE Filename not found` — missing or quoted operand).

#### `LOG` / `STAMP`
```qmodem
LOG FILENAME
STAMP unquoted text up to end of line or semicolon
```
- **Function:** `LOG` opens the QModem activity log file (`WORD`, append mode; close with `TURNOFF LOG`). `STAMP` writes a timestamped line (`HH:MM:SS  MM-DD-YY  STAMP <text>`) to the active log file without displaying it on screen.
- **Errors:** `LOG`: Error 53 (`LOG Filename not found`).

#### `OPENFILE` / `READFILE` / `WRITEFILE` / `CLOSEFILE`
```qmodem
OPENFILE FILENAME READ|REWRITE|APPEND
READFILE VAR
WRITEFILE WORD|STRING
CLOSEFILE
```
- **Function:** Sequential ASCII text file I/O. **Only one file may be open at a time** (automatically closed when the script finishes).
  - `OPENFILE`: `READ` opens existing file for input; `REWRITE` creates/truncates for output; `APPEND` creates (if missing) and appends.
  - `READFILE VAR`: Reads one line into `VAR` (via `ExpandScr`). At end-of-file, sets `VAR` to the exact sentinel string **`_EOF_`**.
  - `WRITEFILE`: Writes `Parse_String(operand)` followed by newline.
  - `CLOSEFILE`: Closes the open file (safe no-op if no file is open).
- **Errors:** Error 210 (`Invalid OPENFILE mode`), Error 211 (`FILE already open`), Error 212 (`ERROR opening FILE`), Error 213 (`FILE not open`), Error 214 (`FILE not open for READ`), Error 215 (`FILE not open for WRITE/APPEND`), Error 216 (`ERROR Writing to FILE`), Error 217 (`ERROR Reading from FILE`), Error 131 (`STRING not defined`).

---

### 5.9 File Transfers

#### `DOWNLOAD` (alias `DOWNLD`)
```qmodem
DOWNLOAD PROTOCOL FILENAME [ASCII_OPTION ...]
DOWNLD   PROTOCOL FILENAME [ASCII_OPTION ...]
```
- **Protocols (`PROTOCOL` first letter, case-insensitive):**
  - `A` = ASCII, `X` = Xmodem, `C` = Xmodem-CRC, `R` = Relaxed Xmodem, `O` = Xmodem-1K, `F` = Xmodem-1K/G, `Y` = Ymodem Batch, `G` = Ymodem/G Batch, `Z` = Zmodem Batch, or any configured external protocol key.
- **For batch protocols (`Y`, `G`, `Z`):** `FILENAME` specifies the destination path/directory.
- **ASCII (`A`) options** (any order, case-insensitive):
  - `XLATE=ON|OFF`
  - `CR=NONE|STRIP|ADDLF`
  - `LF=NONE|STRIP|ADDCR`
- Sets `$SUCCESS` / `$FAIL`.
- **Errors:** Error 5 (`WORD expected`), Error 1 (`DOWNLOAD Filename expected`), Error 14/15 (`Invalid UPLOAD/DOWNLOAD keyword or option`).

#### `UPLOAD` (alias `UPLD`)
```qmodem
UPLOAD PROTOCOL FILENAME [FILENAME2 ... | ASCII_OPTION ...]
UPLD   PROTOCOL FILENAME [FILENAME2 ... | ASCII_OPTION ...]
```
- **Protocols:** Same letters as `DOWNLOAD`.
- **Batch uploads (`Y`, `G`, `Z`):** Accepts multiple space-separated filenames/wildcards on the line, and supports multi-line continuation using a trailing `_` token (`SCRIPTS2.PAS:1022`)!
- **ASCII (`A`) options:**
  - `PACECH=NONE|<char>` — wait for prompt char between lines
  - `PACESPEED=<ms>` — inter-character delay in ms
  - `XLATE=ON|OFF` — output translate table
  - `CR=NONE|STRIP|ADDLF`
  - `LF=NONE|STRIP|ADDCR`
  - `EXPAND=ON|OFF` — prepend space to blank lines
  - `EOLCH=<ascii_int>` — end-of-line character code (e.g. `10`)
- Sets `$SUCCESS` / `$FAIL`.
- **Errors:** Error 5, Error 6 (`UPLOAD Filename expected`), Error 11 (`UPLOAD Filename does not exist`), Error 14 (`Invalid UPLOAD keyword or option`).

---

### 5.10 DOS, Filesystem, Config & Debugging

| Command | Syntax | Description & Errors |
| --- | --- | --- |
| `DOS` / `BIGDOS` | `DOS STRING` / `BIGDOS STRING` | Executes a DOS command via shell (`BIGDOS` swaps QModem out for extra RAM). Errors: 4, 3. |
| `DRIVE` | `DRIVE LETTER` | Changes current DOS drive (`A`–`Z`). Sets `$SUCCESS`/`$FAIL`. Errors: 5, 8. |
| `CHDIR` | `CHDIR PATH` | Changes current directory (`WORD` or `LABEL`, e.g. `C:\QMODEM`). Sets `$SUCCESS`/`$FAIL`. Error: 5. |
| `EDIT` | `EDIT [FILENAME]` | Opens QModem's built-in full-screen editor (or configured browser) on `FILENAME`. |
| `LOADFON` | `LOADFON FILENAME` | Loads a `.FON` dialing directory file (`WORD`). Errors: 51, 140 (`FON Filename does not exist`). |
| `LOADKEY` | `LOADKEY FILENAME` | Loads a `.KEY` function-key macro file (`WORD`). Errors: 52, 150 (`FKEY Filename does not exist`). |
| `FKEY` | `FKEY EXPNUM` | Executes F-key macro `1–48` (`1–12`=F1–F12, `13–24`=Shift, `25–36`=Ctrl, `37–48`=Alt). Error: 7. |
| `DEBUG` | `DEBUG ON\|OFF` | Enables/disables the interactive single-step debugger (`SPACE`=step, `T`=trace 2 lines/s, `G`=go, `S`=show substituted line, `O`=show original line, `U`=show screen under status line). Errors: 5, 70. |

**Interactive `ESC` Abort Menu:** Pressing `ESC` during any running script pauses execution and offers: `S`-Single Step, `T`-Trace, `G`-Go, `A`/`Y`-Abort.

---

### 5.11 QmodemPro 1.5x DOS Extensions

Verified in `QMPRO.OVR` (QmodemPro 1.52 for DOS). Classic 4.5x scripts remain 100% compatible; QmodemPro DOS scripts may additionally contain:

| Keyword | Category | Purpose |
| --- | --- | --- |
| `DELETEF` | Filesystem | Delete a file from disk |
| `RENAMEF` | Filesystem | Rename a file on disk |
| `DEVICE` | Modem/Port | Select a named communications device (replaces `PORT`) |
| `VIDEO` | Screen | Select video/text mode (extends `EGA`) |
| `RIPKEY` | Terminal/RIPscrip | RIPscrip graphics key handling |
| `RIPMOUSE` | Terminal/RIPscrip | RIPscrip mouse event handling |

---

### 5.12 Complete Reserved Keyword List (88 Keywords in QModem 4.51/4.52)

All 88 reserved keywords in exact alphabetical (binary-search) order from `SCRIPTS.PAS`:

```
8_BIT       ASSIGN      ATWRITE     BEEP        BIGDOS      BOX         BREAK       BS_DEL
CAPTURE     CASE        CHDIR       CLOSEFILE   CLRSCR      COLOR       COLORBG     COLORFG
DEBUG       DECR        DELAY       DIAL        DISPLAY     DISPLAYLN   DOORWAY     DOS
DOWNLD      DOWNLOAD    DRIVE       ECHO        EDIT        EGA         EXIST       EXIT
FKEY        FLUSH       GET         GETN        GETNR       GETR        GETSCR      GETX
GOSUB       GOTO        GOTOXY      GRAPHICS    HANGUP      HOST        IF          INCR
INKEY       LINEFEED    LOADFON     LOADKEY     LOG         MUSIC       NOISE       NOTE
ONLINE      OPENFILE    PAUSE       POP         PORT        PRINT       PUSH        PUTSCR
READFILE    RETURN      SCRIPT      SCROLL      SEND        SETCOMM     SPLIT       STAMP
STATUSLN    STRING      SYSTEM      TIMEOUT     TURNOFF     TURNON      UPLD        UPLOAD
WAITFOR     WAITUNTIL   WHEN        WINDOW      WRITE       WRITEFILE   WRITELN     XON/XOFF
```

### 5.13 Complete Error Code Reference (`SCRIPTS.PAS`)

| Code | Message | Code | Message |
| --- | --- | --- | --- |
| `0` | Invalid KEYWORD or TOKEN | `110` | SYSTEM parameter not "Y" or "X" |
| `1` | DOWNLOAD Filename expected | `120` | STRING VARIABLE expected |
| `2` | WORD or LABEL expected | `131` | STRING not defined |
| `3` | STRING length 0 | `140` | FON Filename does not exist |
| `4` | STRING expected | `150` | FKEY Filename does not exist |
| `5` | WORD expected | `160` | PORT selection invalid |
| `6` | UPLOAD Filename expected | `170` | Invalid IF Opcode |
| `7` | INTEGER expected | `180` | GETSCR Nested too deep |
| `8` | DRIVE Letter A..Z expected | `182` | SINGLE or REPEAT parameter expected |
| `9` | SETCOMM Keyword(s) expected | `185` | Too many PUSHes |
| `10` | SCRIPT Filename not found | `186` | Insufficient space for String |
| `11` | UPLOAD Filename does not exist | `187` | Insufficient space for Label |
| `12` | RETURN SCRIPT Filename not found | `190` | INTEGER value required for INCR or DECR |
| `13` | Off Screen Coordinates | `200` | EGA/VGA value must be 25, 43 or 50 |
| `14` | Invalid UPLOAD keyword or option | `210` | Invalid OPENFILE mode |
| `15` | Invalid DOWNLOAD keyword or option | `211` | FILE already open |
| `16` | Target LABEL cannot be a KEYWORD | `212` | ERROR opening FILE |
| `17` | WORD or STRING expected | `213` | FILE not open |
| `20` | LABEL not found | `214` | FILE not open for READ |
| `30` | TURNON Keyword(s) not found | `215` | FILE not open for WRITE/APPEND |
| `31` | GRAPHICS Keyword not found | `216` | ERROR Writing to FILE |
| `40` | TURNOFF Keywords(s) not found | `217` | ERROR Reading from FILE |
| `50` | CAPTURE Filename not found | `230` | ERROR Opening Script File |
| `51` | LOADFON Filename not found | `252` | Invalid Substitute VARIABLE |
| `52` | LOADKEY Filename not found | `253` | Substitute Line too long |
| `53` | LOG Filename not found | `254` | Line too long |
| `54` | Invalid SEND keyword | `255` | Invalid LABEL or misplaced COLON |
| `70` | ON or OFF parameter expected | | |
| `80` | FLUSH keyword not KBD, COM or ALL | | |
| `90` | Too many WHEN's defined | | |
| `100` | SCRIPT/GOSUB nested too deep | | |

---

## 6. Subtle Semantics & Edge Cases for Implementers

1. **Label resolution & duplicates:** `Locate_All_Labels` pre-scans the file before execution, reading only the first token of each line (with `$` and `^` substitution disabled). If a label is defined twice, QModem's linked-list search always jumps to the **first** occurrence. Labels are re-indexed whenever a different script file is entered via `SCRIPT` or `RETURN`.
2. **`WAITFOR` / `WHEN` stream window (`ScriptCount`):**
   - Matching compares the tail of the received stream (`LastCommString(len)`) up to `min(ScriptCount, 255)` bytes.
   - `ScriptCount` resets to `0` at the start of `WAITFOR`, after `SEND`, and after a Type 1 `WHEN` string-send.
   - Consequence: A `WAITFOR` string longer than 255 bytes can never match; and two consecutive `WAITFOR` commands matching substrings from the *same* already-received packet must be aware that the second `WAITFOR` only sees bytes arriving *after* the first `WAITFOR` completed! (In Telnet implementations, read from the socket byte-by-byte or feed one byte at a time into the matcher so leftover bytes from a `recv(4096)` chunk are NOT lost between consecutive `WAITFOR` calls!)
3. **Interactive keystrokes during `WAITFOR`:** While `WAITFOR` is waiting, local keystrokes (except `ESC`) are forwarded directly to the remote host (`SCRIPTS4.PAS:898`). `ESC` interrupts to abort/debug.
4. **`WHEN` does not reset `TIMEOUT`:** When a Type 1 `WHEN "prompt" "reply"` fires inside `WAITFOR`, the `EventTimer` for `WAITFOR` keeps ticking from when `WAITFOR` started. That is why multi-prompt `WHEN` login sequences set a generous `TIMEOUT` (e.g., `TIMEOUT 120` or `TIMEOUT 600`) before the single `WAITFOR "Main Menu"`.
5. **Textual `$` substitution in comments & commands:** Because `Parse_Substitute` runs before comment stripping, `; $UNKNOWN` is a runtime error (`Error 252`) in DOS QModem! Implementers should be careful: either replicate this behavior strictly, or (recommended for modern friendliness) check whether strict compatibility vs. comment-safe substitution is desired, while always warning in the static validator about `$` tokens inside comments.
6. **Cleanup on script termination:** Exiting via `EXIT`, EOF, timeout halt, or `ESC`→Abort automatically closes any open `OPENFILE` handle and restores any un-popped `GETSCR` screens, while **preserving** `CAPTURE`, `LOG`, `TURNON`/`TURNOFF` flags, and `GRAPHICS` mode.

---

## 7. Annotated Real-World Example Scripts

### Example 1: Auto-Login to a Classic BBS / MajorBBS (Using `WHEN` + `WAITFOR`)

Demonstrates the canonical QModem `WHEN` + single `WAITFOR` idiom for handling variable login prompts (bulletins, mail alerts, ANSI detection, pauses) without brittle linear waits:

```qmodem
; Auto-login script for a classic MajorBBS / Wildcat! / PCBoard system
; Run via: bbs mybbs --script login.scr  (or linked to bookmark)

TURNON 8_BIT                    ; Ensure 8-bit CP437 / ANSI cleanliness
TURNOFF CASE                    ; Case-insensitive prompt matching (default)

STRING HANDLE                   ; Declare user variable before use
ASSIGN HANDLE "SysopUser"       ; Assign handle (omit '$' on target)

NOTE Connecting to $BOARD ($NUMBER)...

TIMEOUT 45 LOGIN_TIMEOUT        ; 45-second limit; branch to LOGIN_TIMEOUT on fail

WHEN                            ; Always clear any stale WHEN triggers first
WHEN "ANSI graphics"     "Y^M"  ; Answer ANSI prompt if shown
WHEN "Press [Enter]"     "^M"   ; Dismiss pause/welcome screens
WHEN "Press (Enter)"     "^M"
WHEN "More (Y/N)"        "N^M"  ; Skip long bulletins
WHEN "User-ID"           "$HANDLE^M"
WHEN "First name"        "$HANDLE^M"
WHEN "Password"          "$PASSWORD^M"
WHEN "NO CARRIER"        DISCONNECTED

; Single WAITFOR drives all WHEN responses until main menu appears
WAITFOR "Main Menu"

WHEN                            ; Clear triggers once logged in!
TIMEOUT 60                      ; Restore default halt-on-timeout
NOTE Logged into $BOARD successfully at $TIME.
EXIT

LOGIN_TIMEOUT:
WHEN
DISPLAYLN "^[[1;31mLogin timed out waiting for Main Menu.^[[0m"
EXIT

DISCONNECTED:
WHEN
DISPLAYLN "^[[1;31mRemote host disconnected during login.^[[0m"
EXIT
```

### Example 2: Interactive Popup Menu with `BOX`, `INKEY`, `IF`, and `GOSUB`

Demonstrates logical windowing, screen save/restore, single-key menu input, conditional branching, and subroutines:

```qmodem
; Interactive BBS Quick-Action Menu
STRING CHOICE

GETSCR                          ; Save current terminal screen (level 1)
BOX 20 6 60 15                  ; Draw frame & restrict logical window inside it
COLOR 30                        ; Yellow (14) on Blue (1) = 14 + 16*1 = 30
CLRSCR
DISPLAYLN "  === BBS Quick Actions ==="
DISPLAYLN ""
DISPLAYLN "  [1] Check New Mail"
DISPLAYLN "  [2] Enter Trade Wars 2002"
DISPLAYLN "  [3] Log Off Cleanly"
DISPLAYLN "  [Q] Cancel"
DISPLAY   "  Select: "

MENU_LOOP:
INKEY CHOICE                    ; Wait for 1 keypress (no Enter needed)
IF "$CHOICE" = "1" DO_MAIL
IF "$CHOICE" = "2" DO_TW2002
IF "$CHOICE" = "3" DO_LOGOFF
IF "$CHOICE" = "Q" DONE         ; Case-insensitive: matches 'q' or 'Q'
BEEP 800
GOTO MENU_LOOP

DO_MAIL:
GOSUB RESTORE_UI
SEND "M^M"
WAITFOR "Message Menu"
SEND "N^M"
EXIT

DO_TW2002:
GOSUB RESTORE_UI
SEND "D^M"
WAITFOR "Door"
SEND "TW2002^M"
EXIT

DO_LOGOFF:
GOSUB RESTORE_UI
SEND "G^MY^M"
PAUSE 1500
HANGUP
EXIT

DONE:
GOSUB RESTORE_UI
EXIT

RESTORE_UI:
WINDOW 1 1 $LAST_COL $LAST_ROW  ; Reset logical window to full screen
PUTSCR                          ; Restore saved terminal screen
RETURN
```

### Example 3: Loop Counter, File I/O, and Conditional Automation

Modeled on classic BBS door & QWK mail scripts (`COLONIZE.SCR`, `RUNWAY.SCR`):

```qmodem
; Read a list of BBS commands from cmds.txt and send them with pacing
; Demonstrates EXIST, OPENFILE/READFILE/_EOF_, INCR, numeric IF, and CAPTURE

STRING LINE COUNT MAXLINES      ; Declare longer names before shorter prefixes!
ASSIGN COUNT 0
ASSIGN MAXLINES 25

EXIST cmds.txt HAS_FILE
DISPLAYLN "Error: cmds.txt not found."
EXIT

HAS_FILE:
CAPTURE session.cap             ; Capture all session output + NOTE lines
OPENFILE cmds.txt READ
TIMEOUT 30 ABORT

NEXT_LINE:
READFILE LINE
IF "$LINE" = "_EOF_" FINISHED   ; End-of-file sentinel
IF "$COUNT" >= "$MAXLINES" FINISHED  ; Numeric comparison (both parse as ints)
INCR COUNT
NOTE Sending command #$COUNT: $LINE
SEND "$LINE^M" PACE=20          ; 20 ms inter-character pacing
WAITFOR "Command?"
DELAY 250                       ; Brief quiet pause before next command
GOTO NEXT_LINE

FINISHED:
CLOSEFILE
TURNOFF CAPTURE
NOTE Completed $COUNT commands.
EXIT

ABORT:
CLOSEFILE
TURNOFF CAPTURE
DISPLAYLN "Aborted after $COUNT commands due to timeout."
EXIT
```

---

## 8. Implementation Notes for `bbsterm`

`bbsterm` is a pure-Python, terminal-native BBS Telnet client (`src/bbsterm/cli.py`, `bookmarks.py`, `client.py`, `ansi.py`, `telnet.py`) operating over TCP/Telnet rather than a DOS serial UART. This section defines the exact behavioral mapping and static-validation rules for implementing QModem `.SCR` support in `bbsterm`.

### 8.1 Mapping DOS QModem Semantics to `bbsterm` (Telnet / POSIX Terminal)

#### Connection & Bookmark Mapping
| QModem Feature | `bbsterm` Mapping |
| --- | --- |
| `DIAL "target"` | 1. If `target` matches a saved bookmark name in `~/.config/bbs/bookmarks.json` (or `T<substr>` substring match against bookmark names/hosts), connect to that bookmark's `host:port` and apply its `encoding`.<br>2. If `target` is a 1-based integer (`"1"`), select the Nth bookmark in `bookmarks.json` order.<br>3. If `target` looks like `host:port` or a hostname, connect directly via `socket.create_connection`.<br>4. Populate `$BOARD` (bookmark name or host), `$NUMBER` (`host:port`), `$PASSWORD` (optional bookmark field or env/CLI secret — never log in cleartext!), `$SCRIPT`, `$SPEED` (`"TELNET"` or `"115200"`), `$COM` (`"8-N-1"`), `$PROTOCOL` (`""`).<br>5. If already connected, close previous socket first or report warning. |
| `HANGUP` | Cleanly close the active TCP socket, mark session offline, and set `Script_success = True`. |
| `$ONLINE` / `$OFFLINE` | Reflects whether the TCP socket is currently open and not EOF/errored. |
| `SEND` / `WRITE` / `WRITELN` | Encode outgoing text per active session encoding (`cp437` or `utf-8`), escape Telnet IAC (`0xFF` → `0xFF 0xFF` via `escape_iac()` unless `--raw`), and send over the TCP socket. Handle `^~` as `0.6s` sleep (`time.sleep` or event-loop timer) and `PACE=ms` as per-byte delay. |
| `WAITFOR` / `WHEN` | Match against the **Telnet-decoded payload stream** (output of `TelnetProcessor.feed()`, **before** `AnsiVgaFilter` Truecolor RGB rewriting so raw ANSI sequences like `"^[[0;35m)?"` still match!). **Critical:** Feed received chunks **one byte at a time** into the `WHEN`/`WAITFOR` state machine so bytes arriving in the same `sock.recv(4096)` packet after a `WAITFOR` match remain queued for the *next* `WAITFOR` or `GETX`! |
| `GET` / `GETN` / `GETR` / `GETNR` / `GETX` / `INKEY` | Read from local `stdin_fd` (raw mode) and/or remote payload stream using `select.select`. Honor `TURNON ONLINE` -> `_OFFLINE_` on socket EOF/error. Echo to `stdout_fd` through `AnsiVgaFilter` when appropriate. |
| `CAPTURE` / `TURNOFF CAPTURE` | Open/close `log_fp` (same append-mode raw session capture mechanism as `--log`). `NOTE` also writes to `log_fp` when open. |
| `LOG` / `TURNOFF LOG` / `STAMP` | Separate activity log file handle; `STAMP` appends `HH:MM:SS  MM-DD-YY  STAMP <text>\n`. |
| `DISPLAY` / `DISPLAYLN` / `NOTE` / `ATWRITE` / `CLRSCR` / `GOTOXY` / `COLOR*` / `WINDOW` / `BOX` | Render to `stdout_fd` using ANSI CSI sequences (`\x1b[row;colH`, `\x1b[2J`, `\x1b[r1;r2r` scroll margins or virtual clipping, and `AnsiVgaFilter`'s IBM VGA 24-bit RGB palette for `COLOR` `0–255` attributes!). |
| `GETSCR` / `PUTSCR` | Best-effort via terminal alternate screen (`\x1b[?1049h` / `\x1b[?1049l`) for depth 1, or an internal 80×25 screen buffer if full 3-level nesting is desired. |
| `BEEP` | Emit terminal BEL (`\x07`) if `NOISE` is on. |
| `TURNON` / `TURNOFF` | Map `BS_DEL` ↔ `bs_fix` (`OFF` = `0x08` BS, `ON` = `0x7F` DEL — note inversion vs `bbsterm`'s `bs_fix=True`!), `CASE` ↔ matcher case-sensitivity, `8_BIT` ↔ 7-bit masking, `ECHO` ↔ local echo, `LINEFEED` ↔ CR→CRLF, `ONLINE` ↔ carrier-drop check on `GET*`/`INKEY`, `CAPTURE`/`LOG` ↔ close files. Treat `XON/XOFF`, `PRINT`, `MUSIC`, `SCROLL`, `SPLIT`, `DOORWAY`, `STATUSLN` as no-ops (optionally log debug notice). |
| `GRAPHICS` | `ANSI` / `VT100` / `TTY` toggle ANSI filtering (`vga_colors` / raw); others (`AVATAR`, `TVI925`, `DEBUG_A`, `DEBUG_H`) warn as unsupported emulation. |
| `CHDIR` | `os.chdir(path)` (set `$SUCCESS`/`$FAIL`). |
| `OPENFILE` / `READFILE` / `WRITEFILE` / `CLOSEFILE` / `EXIST` | Standard Python file I/O (`glob.glob` for wildcards in `EXIST`; `_EOF_` on EOF). |
| `SYSTEM X\|Y` | Terminate script and exit `bbsterm` cleanly (restoring `termios` and terminal SGR reset `\x1b[0m\n`). |

#### Unsupported / Stubbed DOS & Serial Commands in `bbsterm`

| Commands | Recommended `bbsterm` Behavior |
| --- | --- |
| `DOWNLOAD`, `DOWNLD`, `UPLOAD`, `UPLD` | **Stub with clear warning** (e.g., `[script] DOWNLOAD/UPLOAD not supported in telnet-only bbsterm`), set `$SUCCESS = False` (`$FAIL = True`), and continue execution so scripts with `IF $FAIL` can degrade gracefully. |
| `SETCOMM`, `PORT`, `BREAK`, `EGA` | **No-op with debug/info warning** (meaningless over TCP/Telnet; do not abort classic scripts that start with `SETCOMM 19200 8 NONE 1`). |
| `HOST`, `LOADFON`, `LOADKEY`, `FKEY`, `EDIT`, `DRIVE` | **Unsupported warning / no-op** (or error in `--strict` mode). `DRIVE` sets `$FAIL` if invoked. |
| `DOS`, `BIGDOS` | **Security boundary:** Disabled by default in `bbsterm` (emit clear refusal warning / error) unless the user explicitly passes an opt-in CLI flag (e.g. `--allow-shell`) to prevent untrusted BBS scripts from executing arbitrary local shell commands! |
| QmodemPro DOS extensions (`DELETEF`, `RENAMEF`, `DEVICE`, `VIDEO`, `RIPKEY`, `RIPMOUSE`) | Recognize in parser so they don't produce opaque "Invalid KEYWORD" errors; report clearly as QmodemPro 1.5x extension (unsupported / opt-in). |

#### In-Session Escape (`Ctrl-]`) vs. QModem `ESC`
- While a script is executing in `bbsterm`, pressing `Ctrl-]` (or `ESC` when prompted) should allow aborting the running script cleanly and returning control to the interactive session (without killing the TCP connection).

---

### 8.2 Recommended Python Implementation Architecture

Because QModem performs dynamic `$` substitution *before* tokenization (allowing even `$0 "Password:"` where `$0` contains `WAITFOR`), the cleanest Python design has two modes sharing one lexical core:

1. **Line Lexer (`lexer.py`)**:
   - Handles line length check (254), tab expansion, `;` comments, `"..."` / `'...'` strings, `,` and space delimiters, `^` control escapes, `$` substitution (with `$$` and `#255` quote-protection), keyword lookup, and `LABEL:` detection.
2. **Static Validator (`validator.py`)**:
   - Runs **without executing** the script (supports a CLI command like `bbs --check-script FILE.SCR` or `bbs script check FILE.SCR`).
   - Performs two passes over raw source lines (Pass 1: collect all `LABEL:` definitions and `STRING` declarations; Pass 2: validate every statement's syntax, operands, and references).
3. **Runtime Interpreter (`runner.py`)**:
   - Maintains script state (`variables`, `when_stack`, `value_stack`, `call_stack`, `open_file`, `timeout_secs`, `timeout_label`, `case_sensitive`, `online_check`, `script_success`, `rolling_rx_buf`, `script_count`).
   - Integrates with `client.py`'s `select.select([sock, stdin_fd, winch_r], ...)` event loop so `WAITFOR`, `PAUSE`, `GET*`, `INKEY`, and `SIGWINCH` NAWS updates all cooperate seamlessly without blocking terminal rendering.

---

### 8.3 Static / Compile-Time Validation Checklist

A CLI script checker (`--check-script`) should report structured diagnostics (`file:line:col: [ERROR|WARNING] message`) covering all of the following checks:

#### Structural & Lexical Checks (Errors)
- [ ] **Line length > 254 characters** (`Error 254`).
- [ ] **Unterminated string literal** (missing closing `"` or `'`).
- [ ] **Bare colon `:`** (`Error 255`) or **label defined using a reserved keyword** (e.g., `EXIT:`, `SEND:`, `ONLINE:` — `Error 16`).
- [ ] **Unknown leading keyword** (`Error 0`) — unless the first token begins with `$` (dynamic command substitution, which should emit a `WARNING` instead).
- [ ] **Empty string literal `""`/`''`** passed to commands that forbid zero-length strings (`SEND`, `WAITFOR`, `WHEN`, `DISPLAY`, `DISPLAYLN`, `WRITE`, `WRITELN`, `ATWRITE`, `DIAL`, `DOS`, `BIGDOS` — `Error 3`).

#### Label & Control-Flow Checks
- [ ] **Undefined target label** (`Error 20`) in `GOTO`, `GOSUB`, `IF`, `EXIST`, `TIMEOUT`, and Type 2 `WHEN` (skip check only if target contains `$` dynamic expansion).
- [ ] **Target label is a reserved keyword** (`Error 16`).
- [ ] **Duplicate label definitions** (`WARNING`: DOS QModem silently jumps to the first definition).
- [ ] **Non-comment tokens following a `LABEL:` on the same line** (`ERROR`: DOS QModem ignores everything after a label on that line).
- [ ] **Unreachable code / unused labels** (`WARNING`, optional).

#### Variable & Substitution Checks
- [ ] **Undeclared `$VAR` reference** (`Error 252`) — not in `$0`–`$9`, not a built-in system variable, and not declared by a `STRING` statement.
- [ ] **Undeclared target variable** (`Error 120`/`131`) in `ASSIGN`, `INCR`, `DECR`, `POP`, `GET*`, `INKEY`, `READFILE`.
- [ ] **Assigning to a read-only system variable** (e.g., `ASSIGN ONLINE 1`, `ASSIGN BOARD "x"`).
- [ ] **Accidental `$` prefix on write target** (e.g., `ASSIGN $FOO "bar"`, `INCR $COUNT`, `GET $NAME 10` — one of the most common QModem authoring bugs!).
- [ ] **Variable name is a reserved keyword** in `STRING` (`Error 16`).
- [ ] **More than 60 user variables declared** (`WARNING` / `ERROR`: DOS QModem silently drops declarations past 60).
- [ ] **Prefix-shadowing hazard** (`WARNING`): a shorter variable name declared *before* a longer variable sharing its prefix (e.g., `STRING A AA` instead of `STRING AA A`), or a variable name starting with a digit or built-in system variable name.
- [ ] **`$` token inside a `;` comment** (`WARNING`: causes `Error 252` in authentic DOS QModem because `$` substitution runs before comment stripping!).

#### Command Argument & Type Checks
- [ ] **Missing or wrong token kind** (`STRING` vs `WORD` vs `EXPNUM`) for every command per §5:
  - `IF`: validate operator is one of `=`, `<>`, `<`, `>`, `<=`, `>=` (`Error 170`), or valid Type 2 condition (`$ONLINE`, `$OFFLINE`, `$SUCCESS`, `$FAIL`, `$INKEY`). Warn on mixed quoted/unquoted operands (`Pad_If` quirk).
  - `TURNON` / `TURNOFF`: validate every flag is in the 14-flag set (plus `CAPTURE`/`LOG` on `TURNOFF` only; error if `TURNON CAPTURE` or `TURNON LOG` — `Error 30`/`40`).
  - `FLUSH`: must be `KBD`, `COM`, or `ALL` (`Error 80`).
  - `DEBUG`: must be `ON` or `OFF` (`Error 70`).
  - `SYSTEM`: must be `X` or `Y` (`Error 110`).
  - `HOST`: must be `SINGLE` or `REPEAT` (`Error 182`).
  - `EGA`: must be `25`, `43`, or `50` (`Error 200`).
  - `OPENFILE`: mode must be `READ`, `REWRITE`, or `APPEND` (`Error 210`).
  - `SETCOMM`: every token must be a valid baud/parity/data/stop keyword (`Error 9`).
  - `GRAPHICS`: must be one of the 7 valid emulations (`Error 31`).
  - `PORT`: must be `COM1`–`COM8` or `ISI1`–`ISI8` (warn on bare `1`–`8` from manual typo).
  - `SEND`: optional second token must be `PACE=<int>` (`Error 54`).
  - `DOWNLOAD`/`UPLOAD`: validate protocol char and ASCII `KEY=VAL` options (`Error 14`/`15`).
  - `FKEY`: integer in `1–48`.
  - `COLOR` (`0–255`), `COLORFG` (`0–31`), `COLORBG` (`0–7`), `BOX`/`WINDOW` (`C1 < C2 <= 80`, `R1 < R2 <= 60`), `ATWRITE` (`COL`, `ROW`, `ATTR 0–255`).
- [ ] **Unexpected trailing tokens** (`WARNING`): e.g., `WAITFOR "prompt" LABEL` (silently ignored in DOS QModem; almost always a bug!).
- [ ] **Lowercase control escapes** (`WARNING`): `^a`–`^z` (broken in DOS QModem 4.51 due to missing `UpCase` in `Control_Substitute`).
- [ ] **Resource balance heuristics** (`WARNING`): `OPENFILE` without matching `CLOSEFILE`; `GETSCR` nesting > 3; > 30 active `WHEN` statements without a clearing `WHEN`; `SCRIPT` referencing a missing file (if static filename).
- [ ] **`bbsterm` portability notices** (`INFO`/`WARNING`): flag commands that are no-ops or unsupported in Telnet-only `bbsterm` (`DOWNLOAD`/`UPLOAD`, `SETCOMM`, `PORT`, `BREAK`, `HOST`, `DOS`/`BIGDOS`, `LOADFON`, `LOADKEY`, `FKEY`, `EGA`).
