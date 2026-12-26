# Telemate Script Language (TMScript) Specification & Reference

> **Primary Source Version:** Telemate **v4.21** (6 February 1996) by Tsung Hu, White River Software.
> **Verified Against:** Official `TMSCRIPT.TXT` (87-page manual), `TELEMATE.TXT`, `README.TXT`, 18 bundled BBS `.SCR` scripts, `HOST.SCR` / `HCONFIG.SCR`, `TOOLBOX1.SCR`–`TOOLBOX3.SCR`, and direct binary inspection of `TMS.EXE`, `TM.EXE`, and `TM.OVL` from the official `TM421-1.ZIP`–`TM421-4.ZIP` shareware distribution.

This document is both a **user reference** for writing Telemate automation scripts and an **authoritative implementation specification** for building a parser, static compiler/checker, and runtime interpreter in `bbsterm`.

---

## Table of Contents

1. [Overview, File Extensions & Version History](#1-overview-file-extensions--version-history)
2. [Lexical Structure](#2-lexical-structure)
3. [Data Types, Variables & Predefined Variables](#3-data-types-variables--predefined-variables)
4. [Expressions & Operators](#4-expressions--operators)
5. [Statements, Control Flow & Procedures](#5-statements-control-flow--procedures)
6. [Formal Grammar (EBNF)](#6-formal-grammar-ebnf)
7. [Built-in Procedures Reference](#7-built-in-procedures-reference)
8. [SET & QUERY Options Reference](#8-set--query-options-reference)
9. [Standard Toolbox Libraries](#9-standard-toolbox-libraries)
10. [TMS.EXE Compiler, Diagnostics & `.TMS` Binary Format](#10-tmsexe-compiler-diagnostics--tms-binary-format)
11. [Annotated Real-World Example Scripts](#11-annotated-real-world-example-scripts)
12. [Implementation Notes for `bbsterm`](#12-implementation-notes-for-bbsterm)

---

## 1. Overview, File Extensions & Version History

### 1.1 Naming & File Extensions (Important)

Classic DOS Telemate uses the following exact naming convention—often misremembered today because of Telix (`.SLT`/`.SLC`) and Procomm (`.ASP`/`.ASX`):

| Artifact | Classic Telemate | Role |
| --- | --- | --- |
| Script **source** file | `*.SCR` | Plain-text ASCII / CP437 TMScript source |
| Script **compiler** | `TMS.EXE` | Compiles `name.SCR` → `name.TMS` (`TMS [/d] [/s] filename`) |
| **Compiled** bytecode | `*.TMS` | Binary p-code file starting with `"TMScript 3.01\x1a  "` |
| Terminal **runtime** | `TM.EXE` / `TM.OVL` | Loads and executes `.TMS`; auto-invokes `TMS.EXE /s` if `.SCR` is newer |

> **Compatibility note for `bbsterm`:** Because modern users sometimes save source scripts with a `.tms` extension (thinking "Telemate Script"), `bbsterm` should treat `.scr` as the canonical source extension while also accepting `.tms` source files—detecting legacy compiled `.TMS` binaries by their 14-byte magic prefix `b"TMScript 3.01\x1a"`.

### 1.2 Language Design Philosophy

As described in `TMSCRIPT.TXT`:
> *"TMScript looks similar to the Pascal language and the syntax is as loose as that of BASIC language. For most of the users, only the `WAITFOR`, `PUT` and maybe the `WHEN` statements are necessary."*

Key architectural traits of TMScript:
- **Line-oriented, statement-based**: One statement per line; no statement terminators (`;` starts a comment, not a terminator).
- **Procedure-only**: Neither built-ins nor user-defined `PROCEDURE`s return values inside expressions. Outputs are returned either through **pass-by-reference parameters** or **predefined global variables** (`FOUND`, `SUCCESS`, `CONNECTED`).
- **Statically typed at compile time, loosely declared by default**: Every variable is either `INTEGER` (32-bit signed) or `STRING` (0–512 bytes). Without `/D`, variables can be implicitly typed on first use; with `/D`, all variables must be explicitly declared.
- **No `GOTO`, no `FOR`, no `THEN`**: Control flow is strictly structured (`IF`/`ELSEIF`/`ELSE`/`ENDIF`, `SWITCH`/`CASE`/`OTHERWISE`/`ENDSWITCH`, `WHILE`/`ENDWHILE`, `REPEAT`/`UNTIL`, `EXIT`, `RETURN`, `STOP`).

### 1.3 TMScript Version History (v3.00–v4.21)

- **v3.00**: Major scripting expansion adding file I/O (`OPEN`/`READ`/`WRITE`/`SEEK`/`TELL`) and string manipulation (`SUBSTR`/`STRPOS`/`STRDEL`/`STRINS`/`STRSET`), enabling `HOST.SCR`.
- **v3.01**: Froze the `.TMS` binary header magic string `"TMScript 3.01\x1a  "` (retained unchanged through v4.21).
- **v4.00** (Jan 1993): Fixed `Set AddLineFeed` and `Query LastCall`; `SUCCESS` reflects external protocol status via `DSZ.LOG`.
- **v4.11** (Jun 1993): Added `SET`/`QUERY QuoteString`; raised `READ` maximum line length to 512 bytes; added `WIDTH.SCR`.
- **v4.20** (Jun 1995): Added `TMS /D` (enforce explicit variable declarations); added `SET`/`QUERY ScriptEcho` and `SET`/`QUERY AltKeys`; added `WAITFOR -1` (wait until string match or keypress); fixed `GETCH` priority and `CONCAT` bugs.
- **v4.21** (Feb 1996): Final DOS release; fixed `INPUT` handling with Alt keys and memory bug with many `WHEN` rules.

---

## 2. Lexical Structure

### 2.1 Character Set & Line Structure

- Source files are 8-bit ASCII / IBM CP437 text (extended CP437 bytes `0x80`–`0xFF` are valid inside string literals, e.g., box-drawing characters in `TOOLBOX1.SCR`).
- Line endings may be CR-LF (`\r\n`) or LF (`\n`).
- **One statement per line**: Each statement must end with a newline (or comment + newline). Putting two statements on one line triggers `new line expected at line N`.
- **No line continuation**: There is no line-continuation token.
- Blank lines and leading/trailing spaces or tabs (`0x20`, `0x09`) are ignored.

### 2.2 Comments

- Any semicolon `;` outside a string literal begins a comment that runs to the end of the line.
- Because `;` starts a comment, an accidental Pascal/C-style trailing semicolon (e.g., `i = i-1;` in official `TOOLBOX2.SCR`) is silently accepted as an empty comment!

### 2.3 Case Sensitivity & 8-Character Identifier Significance

- **Case-insensitive everywhere**: Keywords, variable names, procedure names, predefined variables, `SET`/`QUERY` option names, and token arguments (`On`/`Off`/`ANSI`) are all case-insensitive (`NotDone`, `notdone`, and `NOTDONE` are identical).
- **Identifier syntax**: Must begin with an ASCII letter (`A`–`Z`, `a`–`z`), followed by zero or more ASCII letters or digits (`0`–`9`). Underscores (`_`) are **not** part of classic TMScript identifiers.
- **8-character truncation**: Identifiers may be of any length, but **`TMS.EXE` only stores and compares the first 8 characters** (uppercased).
  - Example from `TMSCRIPT.TXT`: `Number12` and `Number123` refer to the **same** variable.
  - Real-world proof in official `TOOLBOX3.SCR`: parameter `LeftJustify` is referenced as `LeftJustfiy` on line 161, and compiles cleanly because both truncate to `LEFTJUST`.
  - **Keywords, predefined variables, and options are also matched by their first 8 characters** in `TMS.EXE` (e.g., `PROCEDUR`, `OTHERWIS`, `ENDSWITC`, `EXITTELE`, `WAITUNTI`, `CONNECTE`, `ZAUTODOW`).
  - *Implementation note for `bbsterm`*: To maintain 100% compatibility with classic `.SCR` files (including `TOOLBOX3.SCR`), identifiers should normalize via `name[:8].upper()` (or warn in lint mode when two distinct full spellings collide in their first 8 characters).

### 2.4 Reserved Keywords

Direct extraction from `TMS.EXE` (data offset `0x82A2`, 86 fixed-width 9-byte entries) confirms the **complete, exhaustive set of 86 reserved keywords**:

| Category | Keywords (8-char compiler key shown in parentheses where truncated) |
| --- | --- |
| **Declarations** | `INTEGER`, `STRING`, `PROCEDURE` (`PROCEDUR`), `ENDPROC` |
| **Operators** | `AND`, `OR`, `XOR`, `NOT` |
| **Control Flow** | `IF`, `ELSE`, `ELSEIF`, `ENDIF`, `SWITCH`, `CASE`, `OTHERWISE` (`OTHERWIS`), `ENDSWITCH` (`ENDSWITC`), `WHILE`, `ENDWHILE`, `REPEAT`, `UNTIL`, `EXIT`, `RETURN`, `STOP` |
| **Console I/O** | `INPUT`, `INPUTCH`, `PRINT`, `AT`, `CLEAR`, `WHEREX`, `WHEREY` |
| **COM I/O** | `GET`, `GETCH`, `PUT`, `COMINCOUNT` (`COMINCOU`), `COMOUTCOUNT` (`COMOUTCO`), `HANGUP`, `DIAL`, `SEND`, `RECEIVE`, `WAITFOR`, `WHEN`, `WHENIDLE` |
| **File I/O** | `OPEN`, `CREATE`, `APPEND`, `CLOSE`, `READ`, `READCH`, `WRITE`, `TELL`, `SEEK`, `FILESIZE`, `FILEEXIST` (`FILEEXIS`), `DELETE`, `RENAME`, `CHDIR` |
| **String / Conv** | `ATOI`, `ITOA`, `CONCAT`, `LENGTH`, `SUBSTR`, `STRPOS`, `STRDEL`, `STRINS`, `STRSET` |
| **System / Config** | `SET`, `QUERY`, `ALARM`, `DOS`, `DELAY`, `LOGON`, `LOGOFF`, `LOGPAUSE`, `LOGRESUME` (`LOGRESUM`), `IMAGE`, `USAGE`, `EXITTELEMATE` (`EXITTELE`), `SCRIPT`, `DATE`, `TIME`, `WAITUNTIL` (`WAITUNTI`), `LOADFON`, `LOADMAC`, `LOADPAD`, `LOADKEY`, `KEYSTROKE` (`KEYSTROK`) |

**Context-sensitive tokens (NOT globally reserved):**
- `CLEAR` targets: `TEXT`, `KEY`, `COM`
- `SET` / `QUERY` option names (all 71 options, e.g., `Baud`, `Terminal`, `AutoStop`, `Board`, `Password`) — official `HCONFIG.SCR` declares `integer baud` and uses `query baud,INITIALBAUD` in the same script!
- `SET` symbolic value tokens: `On`, `Off`, `TTY`, `ANSI`, `VT52`, `VT102`, `AVATAR`, `PRISM`, `Modem`, `Computer`, `Fossil`, `BIOS`, `None`, `Odd`, `Even`, `Space`, `Mark`, `Crlf`, `Comma`.

**Keywords that do NOT exist in TMScript:**
- No `THEN`, `DO`, `FOR`, `TO`, `STEP`, `NEXT`, `LOOP`, `ENDLOOP`, `GOTO`, `GOSUB`, `CALL`, `FUNCTION`, `SUB`, `BREAK`, `CONTINUE`, `MOD`, `DIV`, `TRUE`, `FALSE`, or statement labels (`Label:`). Scripts that want `TRUE`/`FALSE` declare them as regular `INTEGER` variables (`TRUE = 1`, `FALSE = 0`).

### 2.5 Numeric Literals

- Unsigned decimal digit sequences `0`–`9` (negative numbers are formed by unary `-`).
- 32-bit signed integer range: **`-2147483648` to `2147483647`**. Values outside this range produce `Number out of range at line N`.
- Floating-point (`3.14`), scientific notation (`1e5`), and hexadecimal/octal/binary literals (`0x1F`, `$1F`) are **not** supported.

### 2.6 String Literals & Control-Character Escapes

- Enclosed in **double quotes** `"..."`. Single quotes `'...'` are **not** string delimiters.
- Cannot span multiple lines; an unclosed quote before newline/EOF triggers `String incomplete at line N`.
- Maximum string length at runtime: **512 characters**.
- **Embedded double quote**: Two consecutive double quotes `""` inside a string produce a single `"` character (e.g., `"Say ""hi"""` → `Say "hi"`).
- **Caret (`^`) control-character escapes** (verified directly in `TMS.EXE` lexer at `0x3D95`):
  - At **compile time**, when `^` is followed by an ASCII letter (`A`–`Z`, `a`–`z`) or `[`:
    - `^A`..`^Z` / `^a`..`^z` → ASCII `0x01`..`0x1A` (`toupper(c) - 0x40`)
    - `^[` → ASCII `0x1B` (ESC)
    - Common examples: `"^H"` (BS, `0x08`), `"^I"` (TAB, `0x09`), `"^J"` (LF, `0x0A`), `"^M"` (CR, `0x0D`), `"^["` (ESC, `0x1B`).
  - When `^` is followed by **any other character** (such as `^@`, `^&`, `^$`, `^#`, `^%`, `^*`, `^(`, `^)`, `^^`, `^~`), the compiler emits the **literal two-character sequence** (`'^'` followed by that character) into the string constant. These sequences are then interpreted at **runtime** by `PUT` (and `WHEN` / `WHENIDLE` responses) as Telemate macro symbols (see [`PUT` in Section 7.1](#put)).
  - Note on `^@` (NUL): Although `TMSCRIPT.TXT` lists `"^@"` as NULL, because Telemate stores strings as C NUL-terminated strings internally, `TMS.EXE` keeps `"^@"` as literal `^@` in the string pool and `PUT` transmits `0x00` at runtime.

### 2.7 `#include` Preprocessor Directive

```tms
#include "TOOLBOX1.SCR"
#include "MYLIB.SCR"
```

- Must begin with `#include ` followed by a double-quoted path/filename **including extension** (missing quotes → `'"' expected at line N`; missing file → `Script file not found at line N`).
- Textually inserts the target file at the directive's position before compilation.
- Nesting depth limit: **10 levels** (exceeding triggers `Too many include scripts`).

---

## 3. Data Types, Variables & Predefined Variables

### 3.1 Storage Types vs. Logical Types

TMScript has **2 primitive storage types** and **4 logical/extended types** built on top of them:

| Type | Underlying Storage | Default Value | Representation & Rules |
| --- | --- | --- | --- |
| `INTEGER` | 32-bit signed int | `0` | Range `-2147483648` to `2147483647` |
| `STRING` | 0–512 byte string | `""` | Extended ASCII / CP437 characters |
| *Character* | `STRING` (length 1) | `""` | E.g., `"A"`, `"^M"` |
| *Boolean* | `INTEGER` | `0` (FALSE) | `0` = FALSE, any non-zero = TRUE. Never test `IF x = 1`; test `IF x` or `IF NOT x`. |
| *Date* | `STRING` (length 8) | — | `"MM-DD-YY"` (`DATE` uses `%2d-%02d-%02d`, so months 1–9 have a leading space: `" 1-05-96"`). |
| *Time* | `STRING` (length 8) | — | `"HH:MM:SS"` 24-hour (`%02d:%02d:%02d`, zero-padded). |

### 3.2 Variable Declarations & Implicit Typing

Explicit declarations:
```tms
INTEGER lower, upper, step
STRING message, filename
```

Rules:
- Declarations list a type keyword (`INTEGER` or `STRING`) followed by one or more comma-separated identifiers.
- Recommended at the top of the script or at the top of a `PROCEDURE` body, though `TMS.EXE` permits declarations interspersed at top level (verified in official `HCONFIG.SCR`, line 72: `open "HCONFIG.HST"` followed by `string s`).
- **Without `/D`** (default): Variables at top level do not need to be declared before use—their type is inferred from the first assignment or built-in procedure call. Inside procedures, undeclared names resolve to outer-scope variables if present, or become local variables (manual warns to always declare locals inside procedures).
- **With `/D`** (`TMS /d script`): Any reference to an undeclared variable is a compile error: `Undeclared variable at line N`.
- Once a variable has a type (`INTEGER` or `STRING`), assigning or passing an incompatible type is a compile error (`Type mismatch at line N`).

### 3.3 Predefined Variables

TMScript exposes **6 predefined global integer variables** (plus 9 internal reserved slots `reserve1`–`reserve9` in `TMS.EXE`):

| Variable | 8-char Key | Type | Meaning |
| --- | --- | --- | --- |
| `CONNECTED` | `CONNECTE` | `INTEGER` | `0` (FALSE) when offline/carrier lost; non-zero (`1`–`1000`, phone directory entry number, or `1` if carrier detected without dialing) when online. Updated dynamically on carrier change and after `DIAL`. |
| `FOUND` | `FOUND` | `INTEGER` | Set by `WAITFOR`: `0` (FALSE) on timeout or keypress abort (`t = -1`); otherwise `1`-based index (`1..N`) of the matched string. |
| `SUCCESS` | `SUCCESS` | `INTEGER` | Status flag (`1` = TRUE, `0` = FALSE) set by I/O, file, transfer, and resource commands (complete table below). |
| `LOGGING` | `LOGGING` | `INTEGER` | Current capture log state: `0` = closed, `1` = open & capturing, `2` = paused. |
| `WIDTH` | `WIDTH` | `INTEGER` | Zoomed terminal width in columns (`80` or `132` in DOS; actual terminal columns in `bbsterm`). |
| `HEIGHT` | `HEIGHT` | `INTEGER` | Zoomed terminal height in rows (`screen_height - menu_bar - status_line`, clamped to minimum `24` in DOS; actual terminal rows in `bbsterm`). |

> **Mutability & Shadowing (verified in `HOST.SCR`):** Predefined variables can be **assigned to** by user code (e.g., `HOST.SCR` sets `success = FALSE` / `success = TRUE` inside helper procedures) and can be **shadowed** by local declarations (e.g., `HOST.SCR` declares `integer found` inside `CheckUser`).

#### Complete Table of Built-ins That Set `SUCCESS`

| Built-in | `SUCCESS = TRUE` (non-zero) | `SUCCESS = FALSE` (`0`) |
| --- | --- | --- |
| `ALARM` | User pressed Enter / clicked OK | User pressed Esc or alarm timeout elapsed |
| `APPEND` | File opened or created | Cannot open/create file |
| `CHDIR` | Directory changed | Invalid path |
| `CLOSE` | File closed | Error closing file |
| `CREATE` | File created/truncated | Cannot create file |
| `DELETE` | File(s) deleted | Cannot delete / not found |
| `FILESIZE` | File size retrieved | Cannot open/stat file |
| `GETCH` | Character read from COM into `ch` | Incoming buffer empty (non-blocking) |
| `INPUTCH` | Key read from keyboard into `ch` | Keyboard buffer empty (non-blocking) |
| `LOADFON` / `LOADKEY` / `LOADMAC` / `LOADPAD` | Resource file loaded | File not found / error |
| `LOGON` | Log file opened (`LOGGING = 1`) | Cannot create/open log file |
| `OPEN` | Existing file opened | File does not exist / cannot open |
| `READ` / `READCH` | Line / character read | End of file or read error |
| `RECEIVE` / `SEND` | Transfer completed | Transfer aborted/failed (always TRUE for external protocols unless `DSZ.LOG` parsed in v4.00+) |
| `RENAME` | File renamed/moved | Cannot rename |
| `SEEK` / `TELL` | Position updated / queried | Disk / handle error |
| `WRITE` | Data written to file | Disk / write error |

---

## 4. Expressions & Operators

### 4.1 Operator Precedence & Associativity

From **highest** to **lowest** precedence (left-to-right associativity within the same level):

| Precedence | Operators | Category | Operand Types | Result Type |
| --- | --- | --- | --- | --- |
| 1 (highest) | `( expr )` | Grouping | Any | Same as `expr` |
| 2 | Unary `-` | Negation | `INTEGER` | `INTEGER` |
| 3 | `*`, `/` | Multiplicative | `INTEGER`, `INTEGER` | `INTEGER` |
| 4 | `+`, `-` | Additive | `INTEGER`, `INTEGER` | `INTEGER` |
| 5 | `=`, `<>`, `<`, `<=`, `>`, `>=` | Relational | Both `INTEGER`, or both `STRING` | `INTEGER` (`0` or `1`) |
| 6 | `NOT` | Logical NOT | `INTEGER` (boolean) | `INTEGER` (`0` or `1`) |
| 7 (lowest) | `AND`, `OR`, `XOR` | Logical binary | `INTEGER`, `INTEGER` | `INTEGER` (`0` or `1`) |

> **Important notes:**
> - **No string `+` operator**: Applying `+`, `-`, `*`, `/` to strings is a **compile-time error** (`Invalid string operation at line N`). Use `CONCAT dest, src` instead.
> - **Integer division**: `/` truncates toward zero (standard C 32-bit signed integer division). Division by `0` triggers runtime error `Division by zero`. There is no modulo (`%`/`MOD`) operator—scripts compute remainders via `y - (y / 4) * 4` (as in `TOOLBOX3.SCR`).
> - **Boolean operators**: `NOT`, `AND`, `OR`, `XOR` are **logical** (truthiness-based), not bitwise.
> - **Precedence of `NOT` vs `AND`/`OR`**: Because relational operators bind tighter than `NOT`, and `NOT` binds tighter than `AND`/`OR`/`XOR`, expressions like `while success and not found` and `if len < 4 or not valid` work without extra parentheses!

### 4.2 Exact String, Date & Time Relational Semantics

When both operands of `=`, `<>`, `<`, `<=`, `>`, `>=` are `STRING`s, the Telemate VM (verified directly from `TM.EXE` disassembly at `0x36AA0`–`0x37454`) executes the following exact 3-step decision tree:

#### Step 1: Automatic Date Comparison
If **both** operands match the date pattern:
- length `== 8`
- `s[2] == '-'` and `s[5] == '-'`
- characters at indices `0, 1, 3, 4, 6, 7` are ASCII digits (or leading space at index `0` for `DATE` output `" 1-05-96"`—both `' '` and `'0'` at index `0` are treated as equal!)

Then they are compared chronologically in `YY`, `MM`, `DD` order (2-digit year, so `"12-31-89" < "01-01-90"` is `TRUE` and `" 1-05-96" = "01-05-96"` is `TRUE`).

#### Step 2: Automatic Time Comparison
Otherwise, if **both** operands match the time pattern:
- length `== 8`
- `s[2] == ':'` and `s[5] == ':'`
- characters at indices `0, 1, 3, 4, 6, 7` are ASCII digits

Then they are compared chronologically in `HH:MM:SS` order (standard ASCII lexicographical order).

#### Step 3: General Case-Insensitive String & Substring Comparison
Otherwise, let `A = lhs.upper()` and `B = rhs.upper()`. Compute comparison code `cmp`:
- If `A == B` → `cmp = 0`
- Else if `A` is a substring of `B` (`A in B`) → `cmp = -1`
- Else if `B` is a substring of `A` (`B in A`) → `cmp = +1`
- Else → `cmp = 9999` (incomparable)

Then the six relational operators evaluate as:

| Operator | VM Condition | Meaning for General Strings (case-insensitive) | Example | Result |
| --- | --- | --- | --- | --- |
| `A = B` | `cmp == 0` | Equal | `"hello" = "Hello"` | `TRUE` |
| `A <> B` | `cmp != 0` | Not equal | `"dog" <> "car"`, `"" <> "a"` | `TRUE` |
| `A < B` | `cmp < 0 and cmp != 9999` | `A` is a **proper substring** of `B` | `"bye" < "goodbye"` | `TRUE` |
| `A <= B` | `cmp <= 0 and cmp != 9999` | `A` is a **substring of or equal to** `B` | `"^[" <= s` | `TRUE` if ESC in `s` |
| `A > B` | `cmp > 0 and cmp != 9999` | `A` is a **proper superstring** of `B` | `"goodbye" > "bye"` | `TRUE` |
| `A >= B` | `cmp >= 0 and cmp != 9999` | `A` is a **superstring of or equal to** `B` | `"abc" >= "xyz"` | `FALSE` |

> **Manual Errata Resolved via Binary Verification:**
> 1. `TMSCRIPT.TXT` p. 13 contains a swapped-operand typo showing `"goodbye" < "bye"` as `TRUE`. Both p. 12 (`s1 < s2 if s1 is a sub-string of s2`), p. 18 (`IF "^[" <= s`), and the actual `TM.EXE` machine code (`0x372B1`–`0x37301`) confirm that **`lhs < rhs` tests whether `lhs` is a proper substring of `rhs`**.
> 2. `TMSCRIPT.TXT` p. 12 claims `s5 <> s6` tests "neither substring nor superstring", which would break `if ss <> ""` in `HCONFIG.SCR`. The actual `TM.EXE` machine code (`0x3738B`: `or si, si; jz false`) confirms **`<>` is standard case-insensitive string inequality (`A != B`)**.

---

## 5. Statements, Control Flow & Procedures

### 5.1 Assignment Statement

```tms
var = expression
```

- `expression` must have the same type (`INTEGER` or `STRING`) as `var`.

### 5.2 `IF` / `ELSEIF` / `ELSE` / `ENDIF`

```tms
IF condition1
    statements1
ELSEIF condition2
    statements2
ELSE
    statements3
ENDIF
```

- No `THEN` keyword!
- `condition` must be an `INTEGER` (boolean) expression; non-zero is true.
- `ELSEIF` and `ELSE` clauses are optional; any number of `ELSEIF` clauses may appear before an optional `ELSE`.

### 5.3 `SWITCH` / `CASE` / `OTHERWISE` / `ENDSWITCH`

```tms
SWITCH expression
    CASE value1:
        statements1
    CASE value2, value3:
        statements2
    OTHERWISE:
        statements3
ENDSWITCH
```

- `expression` may be `INTEGER` or `STRING`.
- Every `CASE` label value must match the type of `expression`. Multiple values may be comma-separated (`CASE "X", "Y", "Z":`).
- Statements may begin on the same line after `:` (e.g., `CASE 1: PRINT "one"`) or on subsequent lines.
- **No fall-through**: Execution of a matched `CASE` stops automatically at the next `CASE`, `OTHERWISE`, or `ENDSWITCH`.
- `OTHERWISE:` is optional and must appear after all `CASE` clauses.
- String `CASE` matching is case-insensitive (`=`).

### 5.4 `WHILE` / `ENDWHILE`

```tms
WHILE condition
    statements
ENDWHILE
```

- Top-tested loop: evaluates `condition` before each iteration; exits when `condition` is `0`.

### 5.5 `REPEAT` / `UNTIL`

```tms
REPEAT
    statements
UNTIL condition
```

- Bottom-tested loop: executes body at least once; repeats while `condition` is `0` (FALSE) and exits when `condition` becomes non-zero (TRUE).

### 5.6 `EXIT`

```tms
EXIT
```

- Immediately exits the innermost enclosing `WHILE` or `REPEAT` loop (equivalent to `break` in C/Python).
- Using `EXIT` outside a `WHILE`/`REPEAT` loop is a compile-time error: `Misplacing Exit statement at line N`.
- Note: `EXIT` does **not** exit a `SWITCH` or a `PROCEDURE` (use `RETURN` for procedures, `STOP` for the whole script).

### 5.7 `PROCEDURE` / `ENDPROC` & `RETURN`

```tms
PROCEDURE swap INTEGER value1, value2
    INTEGER temp
    temp = value1
    value1 = value2
    value2 = temp
ENDPROC
```

#### Parameter Declaration Syntax
- Parameters follow the procedure name without enclosing parentheses.
- Each type keyword (`INTEGER` or `STRING`) applies to all following comma-separated parameter names until another type keyword appears:
  ```tms
  PROCEDURE PhoneRead INTEGER number, STRING name, password, linkscript, logfile, phone, INTEGER total, STRING last
  ```
- Procedures with no parameters omit the parameter list (`PROCEDURE HostBegin`).

#### Calling Convention: Pass-by-Reference vs. Pass-by-Value
Procedures are invoked as standalone statements without outer parentheses:
```tms
swap i, j
countDown 100
countDown (n)
```

TMScript determines parameter passing **at the call site**:
- **Bare variable** (e.g., `countDown n`) → **Pass by reference**: modifying the parameter inside the procedure mutates the caller's variable directly!
- **Constant, compound expression, or parenthesized variable** (e.g., `countDown 100`, `countDown n * 2`, `countDown (n)`) → **Pass by value**: the procedure receives a temporary copy and caller variables are unaffected.

#### Scope & Nesting
- Procedures may be **nested** inside other procedures up to **10 levels deep** (exceeding triggers `Nested too deep`).
- Lexical scoping: an inner procedure can read/write variables declared in enclosing procedures or at global scope, and local declarations shadow outer variables of the same 8-character name.
- Procedures must be declared before they are called (single-pass compiler).
- `RETURN` exits the current procedure immediately (optional at the end of `ENDPROC`).
- Recursion is permitted until stack exhaustion (`Stack overflow`).

---

## 6. Formal Grammar (EBNF)

Below is an unambiguous EBNF grammar suitable for writing a recursive-descent parser in Python:

```ebnf
program        = { line } EOF ;
line           = ( include_dir | decl_stmt | proc_decl | statement )? EOL ;

include_dir    = "#include" STRING_LIT ;

decl_stmt      = type_kw IDENT { "," IDENT } ;
type_kw        = "INTEGER" | "STRING" ;

proc_decl      = "PROCEDURE" IDENT [ param_list ] EOL
                 { proc_body_line }
                 "ENDPROC" ;
param_list     = param_group { "," param_group } ;
param_group    = type_kw IDENT { "," IDENT } ;
proc_body_line = ( decl_stmt | proc_decl | statement )? EOL ;

statement      = if_stmt
               | switch_stmt
               | while_stmt
               | repeat_stmt
               | "EXIT"
               | "RETURN"
               | "STOP"
               | builtin_stmt
               | assign_stmt
               | proc_call ;

assign_stmt    = IDENT "=" expr ;
proc_call      = IDENT [ expr { "," expr } ] ;

if_stmt        = "IF" expr EOL
                 { stmt_line }
                 { "ELSEIF" expr EOL { stmt_line } }
                 [ "ELSE" EOL { stmt_line } ]
                 "ENDIF" ;

switch_stmt    = "SWITCH" expr EOL
                 { case_clause }
                 [ otherwise_clause ]
                 "ENDSWITCH" ;
case_clause    = "CASE" expr { "," expr } ":" [ statement ] EOL { stmt_line } ;
otherwise_clause = "OTHERWISE" ":" [ statement ] EOL { stmt_line } ;

while_stmt     = "WHILE" expr EOL { stmt_line } "ENDWHILE" ;
repeat_stmt    = "REPEAT" EOL { stmt_line } "UNTIL" expr ;

stmt_line      = statement? EOL ;

(* Special built-in syntactic forms *)
print_stmt     = "PRINT" [ expr { "," expr } [ "," ] ] ;
put_stmt       = "PUT"   [ expr { "," expr } [ "," ] ] ;
write_stmt     = "WRITE" [ expr { "," expr } [ "," ] ] ;
clear_stmt     = "CLEAR" ( "TEXT" | "KEY" | "COM" ) ;
set_stmt       = "SET"   OPTION_NAME "," ( OPTION_TOKEN | expr ) ;
query_stmt     = "QUERY" OPTION_NAME "," IDENT ;
waitfor_stmt   = "WAITFOR" expr { "," expr } ;   (* 1 int, or 1+ strings [+ 1 int] *)

(* Expressions, lowest to highest precedence *)
expr           = logic_expr ;
logic_expr     = not_expr { ( "AND" | "OR" | "XOR" ) not_expr } ;
not_expr       = "NOT" not_expr | rel_expr ;
rel_expr       = add_expr [ ( "=" | "<>" | "<" | "<=" | ">" | ">=" ) add_expr ] ;
add_expr       = mul_expr { ( "+" | "-" ) mul_expr } ;
mul_expr       = unary_expr { ( "*" | "/" ) unary_expr } ;
unary_expr     = "-" unary_expr | primary ;
primary        = INT_LIT | STRING_LIT | IDENT | "(" expr ")" ;
```

> **Disambiguating `assign_stmt` vs `proc_call`:** Look ahead 1 token after `IDENT`: if the next token is `=`, parse `assign_stmt`; otherwise, if `IDENT` is a known `PROCEDURE`, parse `proc_call` (otherwise syntax/undeclared error).
>
> **Pass-by-reference detection:** In the AST for `proc_call` and built-in `out` parameters, preserve whether an argument expression was a bare `IdentExpr` vs a parenthesized `ParenExpr(IdentExpr)` or compound expression!

---

## 7. Built-in Procedures Reference

All **64 built-in procedures** in Telemate 4.21 are documented below. Parameter modes:
- **`in`**: accepts any expression of the required type (`int` or `str`).
- **`out`** / **`in-out`**: requires a **variable** (`IDENT`) of the required type (passing a literal or expression is a compile error).

### 7.1 Communications & Automation (COM I/O)

#### `PUT`
```tms
PUT
PUT expr1 [, expr2, ...] [,]
```
Sends zero or more string or integer expressions to the remote system. Integers are formatted in base 10.
- Appends a carriage return (`^M`, `0x0D`) **automatically** unless the argument list ends with a trailing comma `,`.
- Bare `PUT` sends a single CR (`0x0D`).
- **Runtime Macro Sequences** interpreted by `PUT` (and `WHEN` / `WHENIDLE` response strings):

| Macro | Action |
| --- | --- |
| `^A`–`^Z`, `^[` | Control characters ASCII `0x01`–`0x1A`, `0x1B` (compiled in string literals) |
| `^@` | ASCII NUL (`0x00`) |
| `~` | Pause 0.5 seconds (multiple `~` stack: `~~~~` = 2.0 s) |
| `^^` | Send literal `^` character |
| `^~` | Send literal `~` character |
| `^#` | Drop DTR to hang up modem |
| `^%` | Send serial BREAK signal |
| `^$` | Send memo field of current phone directory entry / bookmark |
| `^&` | Send password field of current phone directory entry / bookmark |
| `^*` | Send modem hangup string |
| `^(` | Send modem init string |
| `^)` | Send modem answer string |

#### `WAITFOR`
```tms
WAITFOR timeout_int
WAITFOR str1 [, str2, ..., strN]
WAITFOR str1 [, str2, ..., strN], timeout_int
```
Waits for any of `str1..strN` to appear in incoming remote data, or sets the default timeout.
- `WAITFOR t` (single integer argument): sets the persistent default timeout to `t` seconds without waiting.
- `WAITFOR s1, ..., sN`: waits using the current default timeout.
- `WAITFOR s1, ..., sN, t`: updates the default timeout to `t` seconds and waits.
- **Special timeout values**:
  - `t > 0`: wait up to `t` seconds.
  - `t = 0`: wait indefinitely (no timeout).
  - `t = -1` (v4.20+): no timeout, but abort and return with `FOUND = 0` if the user presses any key.
- **Matching rules**: Case-insensitive substring stream match on incoming remote data.
- **Result**: Sets `FOUND` to `1..N` (1-based index of whichever string matched first) or `0` (FALSE) on timeout/key-abort.

#### `WHEN`
```tms
WHEN wait_str, response_str
WHEN wait_str, ""
```
Registers a persistent background trigger active for the remainder of the script.
- Whenever `wait_str` (case-insensitive) appears in incoming remote data, `response_str` is automatically transmitted (supporting `PUT` macro sequences, **without** an implicit trailing CR—include `"^M"` explicitly if needed).
- Calling `WHEN wait_str, new_response` replaces the response for `wait_str`.
- Calling `WHEN wait_str, ""` cancels the trigger for `wait_str`.
- Active during `WAITFOR`, `DELAY`, `REPEAT`/`WHILE` loops, etc., until the script terminates.

#### `WHENIDLE`
```tms
WHENIDLE seconds_int, send_str
```
Registers an inactivity trigger: if no incoming or outgoing COM/network I/O occurs for `seconds_int` seconds, transmits `send_str` (supporting `PUT` macro sequences, no implicit CR) and resets the idle timer.
- Active until the end of the script.
- Cancel with `WHENIDLE 0, ""` (either `seconds_int = 0` or `send_str = ""` cancels it).

#### `GET`
```tms
GET out_str
```
Blocks and collects characters from the remote system until CR (`^M`, `0x0D`) is received. The terminating CR is discarded. Does **not** process backspaces (`^H`); pass through `CONCAT` if backspace editing is desired.

#### `GETCH`
```tms
GETCH out_ch
```
Non-blocking read of a single character from the remote incoming buffer.
- Sets `SUCCESS = 1` and stores the 1-char string in `out_ch` if a byte was available; otherwise returns immediately with `SUCCESS = 0`.

#### `CLEAR COM`
```tms
CLEAR COM
```
Flushes/discards all pending unread bytes in the incoming (and outgoing) COM buffer.

#### `COMINCOUNT` / `COMOUTCOUNT`
```tms
COMINCOUNT out_int
COMOUTCOUNT out_int
```
Stores the number of bytes currently buffered in the incoming (DOS: 8000-byte) or outgoing (DOS: 2000-byte) COM buffer into `out_int`.

#### `DIAL`
```tms
DIAL
DIAL dial_list_str
```
Dials entries from the phone directory (`dial_list_str` is space-separated entry numbers, e.g. `"1 3 6"`). If omitted, redials `DialList`.
- Respects `DialAttempt`, `DialPause`, `DialTime`, `MultiLine`.
- Sets `CONNECTED` to the connected entry number (`1..1000`), or `0` if aborted / attempts exhausted.

#### `HANGUP`
```tms
HANGUP
```
Hangs up the active connection (sends modem hangup string, or drops DTR if hangup string is `^#`). Sets `CONNECTED = 0`.

#### `RECEIVE` / `SEND`
```tms
RECEIVE protocol_str [, filename_str]
SEND protocol_str, filenames_str
```
Downloads (`RECEIVE`) or uploads (`SEND`) files using the specified single-letter protocol code (case-insensitive) or external protocol menu key:

| Code | Protocol | `RECEIVE` needs filename? | `SEND` supports multiple/wildcards? |
| --- | --- | --- | --- |
| `"Z"` | Zmodem | No | Yes |
| `"Y"` | Ymodem | No | No |
| `"G"` | Ymodem-G | No | Yes |
| `"B"` | Batch Ymodem | No | Yes |
| `"X"` | Xmodem | Yes | No |
| `"O"` | Xmodem-1K | Yes | No |
| `"R"` | Relaxed Xmodem | Yes | No |
| `"T"` | Telink | No | Yes |
| `"S"` | SEAlink | No | Yes |
| `"M"` | Modem7 | No | Yes |
| `"K"` | Kermit | No | Yes |
| `"C"` | CIS Quick B | No | Yes |
| `"A"` | ASCII | Yes | No |

- `SEND` `filenames_str` accepts space-separated filenames and `*`/`?` wildcards. Empty `""` uses Telemate's guessed filename if `GuessFile` is on.
- Sets `SUCCESS = 1` on completion, `0` on abort.
- For scripted Zmodem downloads, disable `zAutoDownload` before requesting the download from the BBS, then restore it afterward.

---

### 7.2 Console / Terminal I/O

#### `PRINT`
```tms
PRINT
PRINT expr1 [, expr2, ...] [,]
```
Writes zero or more string or integer expressions to the **local** terminal screen (not sent to remote).
- Appends a newline automatically unless terminated by a trailing comma `,`.
- ANSI/terminal escape codes inside strings (e.g., `"^[[2J"`, `"^[[33m"`) are rendered by the local terminal emulator.

#### `AT`
```tms
AT col_int, row_int
```
Positions the local terminal cursor to `(col, row)`, **0-based** (`(0, 0)` is top-left; `(79, 24)` is bottom-right on an 80×25 terminal).

#### `WHEREX` / `WHEREY`
```tms
WHEREX out_col_int
WHEREY out_row_int
```
Stores the current **0-based** horizontal (`0..WIDTH-1`) or vertical (`0..HEIGHT-1`) cursor position in the terminal window.

#### `CLEAR TEXT`
```tms
CLEAR TEXT
```
Clears the local terminal window, resets display attributes to initial defaults, and moves cursor to `(0, 0)`.

#### `INPUT`
```tms
INPUT out_str
```
Reads a line of text from the local keyboard until Enter (`^M`, discarded).
- Does **not** strip `^H` (backspace); idiomatic scripts normalize via `s = ""; CONCAT s, raw`.
- **Keyboard-capture rule**: Calling `INPUT` or `INPUTCH` diverts local keyboard input into the script's keyboard buffer instead of sending keystrokes to the remote host. Call `CLEAR KEY` when done reading keyboard input so normal interactive typing resumes!

#### `INPUTCH`
```tms
INPUTCH out_ch
```
Non-blocking read of a single keypress from the local keyboard buffer.
- Captures keyboard input (see `INPUT` / `CLEAR KEY`).
- Sets `SUCCESS = 1` and stores the 1-char string in `out_ch` if a key was available; otherwise returns immediately with `SUCCESS = 0`.

#### `CLEAR KEY`
```tms
CLEAR KEY
```
Flushes the script keyboard buffer and **releases keyboard capture** taken by `INPUT`/`INPUTCH`, restoring direct keyboard forwarding to the remote host.

---

### 7.3 String Manipulation & Conversion

All string indices are **1-based**. Maximum string length is **512 characters**.

| Syntax | Modes | Behavior |
| --- | --- | --- |
| `LENGTH s, len` | `in str`, `out int` | Sets `len` to character count of `s` (`0` for `""`). |
| `CONCAT dest, src` | `in-out str`, `in str` | Appends `src` to `dest`. **Special behavior:** every `^H` (`0x08`) byte in `src` erases the last character of `dest` instead of appending `^H`! (Used ubiquitously to process backspaces after `GET`/`INPUT`.) |
| `SUBSTR src, pos, count, dest` | `in str`, `in int`, `in int`, `out str` | Extracts `count` chars from `src` starting at 1-based `pos` into `dest`. |
| `STRPOS str, substr, pos` | `in str`, `in str`, `out int` | Finds first **case-insensitive** occurrence of `substr` in `str`. Sets `pos` to 1-based index, or `0` if not found. |
| `STRDEL str, pos, count` | `in-out str`, `in int`, `in int` | Deletes `count` chars from `str` starting at 1-based `pos`. |
| `STRINS str, substr, pos` | `in-out str`, `in str`, `in int` | Inserts `substr` into `str` at 1-based `pos`. If `pos > len(str) + 1`, pads gap with spaces `' '`. |
| `STRSET str, ch, pos, count` | `in-out str`, `in str`, `in int`, `in int` | Overwrites `count` chars of `str` starting at 1-based `pos` with character `ch`. If `pos > len(str) + 1`, pads gap with spaces `' '` (and extends `str` if `pos + count - 1 > len(str)`). |
| `ATOI s, i` | `in str`, `out int` | Parses decimal integer string `s` into `i` (`0` if non-numeric; skips leading whitespace/sign like C `atol`). |
| `ITOA i, s` | `in int`, `out str` | Formats 32-bit signed integer `i` as base-10 string into `s`. |

---

### 7.4 File Handling

TMScript maintains **one active open file handle** at a time (opened read/write in binary mode `r+b`/`w+b`/`a+b` in `TM.EXE`). Opening a new file automatically closes any previously open file. `OPEN` and `APPEND` strip any trailing DOS EOF marker (`0x1A`, Ctrl-Z).

| Syntax | Modes | Behavior & `SUCCESS` |
| --- | --- | --- |
| `OPEN filename` | `in str` | Opens existing file read/write at offset 0. Closes prior open file. Sets `SUCCESS`. |
| `CREATE filename` | `in str` | Creates new file (truncates if existing) for read/write. Sets `SUCCESS`. |
| `APPEND filename` | `in str` | Opens or creates file for read/write and seeks to end. Sets `SUCCESS`. |
| `CLOSE` | — | Closes active file. Sets `SUCCESS`. |
| `READ out_str` | `out str` | Reads next line (up to 512 bytes) up to CR-LF (or LF); strips line terminator. Sets `SUCCESS = 0` at EOF. |
| `READCH out_ch` | `out str` | Reads single byte as 1-char string. Sets `SUCCESS = 0` at EOF. |
| `WRITE [e1, e2, ...] [,]` | `in int\|str...` | Writes expressions to active file; appends CR-LF (`^M^J`) unless trailing comma `,` is present. Sets `SUCCESS`. |
| `SEEK pos` | `in int` | Sets byte offset (`0` = start of file; **`-1` = end of file**). Sets `SUCCESS`. |
| `TELL out_pos` | `out int` | Stores current byte offset into `out_pos`. Sets `SUCCESS`. |
| `FILEEXIST filename, flag` | `in str`, `out int` | Sets `flag` to `1` if file/dir exists (wildcards `*`/`?` allowed), else `0`. |
| `FILESIZE filename, size` | `in str`, `out int` | Stores byte length of `filename` in `size`. Sets `SUCCESS`. |
| `DELETE filename` | `in str` | Deletes file(s) (wildcards allowed). Sets `SUCCESS`. |
| `RENAME old, new` | `in str`, `in str` | Renames/moves file (no wildcards). Sets `SUCCESS`. |
| `CHDIR path` | `in str` | Changes working directory. Sets `SUCCESS`. |

---

### 7.5 Logging, Capture, Resources & Miscellaneous

| Syntax | Modes | Behavior |
| --- | --- | --- |
| `LOGON [filename]` | `in str` (opt) | Opens session capture log (`filename`, or previous `LOGON` file, or entry's log file, or `"TM.LOG"`). Sets `SUCCESS` and `LOGGING = 1`. |
| `LOGOFF` | — | Closes session log. Sets `LOGGING = 0`. |
| `LOGPAUSE` | — | Pauses session capture. Sets `LOGGING = 2`. |
| `LOGRESUME` | — | Resumes paused capture. Sets `LOGGING = 1`. |
| `IMAGE [filename]` | `in str` (opt) | Appends current terminal screen snapshot to `filename` (or last image file). |
| `USAGE msg` | `in str` | Appends timestamped `msg` to usage log (`TM.USE`). |
| `DELAY tenths` | `in int` | Suspends script execution for `tenths` **tenths of a second** (e.g., `DELAY 15` = 1.5 s, `DELAY 50` = 5.0 s). `WHEN`/`WHENIDLE` remain active during `DELAY`. |
| `DATE out_str` | `out str` | Stores system date in `"MM-DD-YY"` (`%2d-%02d-%02d`, leading space for months 1–9). |
| `TIME out_str` | `out str` | Stores system time in 24-hour `"HH:MM:SS"` (`%02d:%02d:%02d`). |
| `WAITUNTIL time_str` | `in str` | Pauses until system clock passes `time_str` (`"HH:MM:SS"` 24-hour). |
| `ALARM [msg]` | `in str` (opt) | Displays modal alarm prompt/bell (`^J` separates lines in `msg`). Sets `SUCCESS = 1` on Enter/OK, `0` on Esc/timeout. |
| `KEYSTROKE str` | `in str` | Injects simulated local keystrokes (same syntax as `^-` macro without the `^-` prefix: literals, `^A`–`^Z`, `^[`, `^^`, `` `XXXX `` 4-hex-digit PC scan code, `` `` `` literal backtick). |
| `DOS [cmd]` | `in str` (opt) | Executes shell command `cmd`, or launches interactive shell if omitted. |
| `SCRIPT name` | `in str` | **Chains** execution: terminates current script and starts `name` (without `.SCR`/`.TMS` extension, looked up in `DirScript` if no path). |
| `STOP` | — | Terminates the current script cleanly (returns control to interactive terminal). |
| `EXITTELEMATE [code]` | `in int` (opt) | Exits Telemate completely with exit code `code` (default `0`). |
| `LOADFON file` | `in str` | Loads phone directory `.FON` (default ext `.FON`). Sets `SUCCESS`. |
| `LOADKEY file` | `in str` | Loads keyboard translation table `.KEY`. Sets `SUCCESS`. |
| `LOADMAC file` | `in str` | Loads macro table `.MAC`. Sets `SUCCESS`. |
| `LOADPAD file` | `in str` | Loads keypad table `.PAD`. Sets `SUCCESS`. |
| `SET option, value` | `OPTION`, `in` | Sets a Telemate configuration option (see [Section 8](#8-set--query-options-reference)). |
| `QUERY option, var` | `OPTION`, `out` | Reads a Telemate configuration or connection-entry option into `var`. |

---

## 8. SET & QUERY Options Reference

All **71 options** verified directly from `TMS.EXE` (`0x881A`–`0x8A5B`). Option names are case-insensitive and matched on their first 8 characters.

Boolean options accept integer `0`/`1` or symbolic tokens `Off`/`On`. Enumerated options accept integers or their named tokens:
- **`Connection`**: `Modem` (`0`), `Computer` (`1`), `Fossil` (`2`), `BIOS` (`3`)
- **`Parity`**: `None` (`0`), `Odd` (`1`), `Even` (`2`), `Space` (`3`), `Mark` (`4`)
- **`Terminal`**: `TTY` (`0`), `ANSI` (`1`), `VT52` (`2`), `VT102` (`3`), `AVATAR` (`4`), `PRISM` (`5`)
- **`Tag`**: `Space` (`0`), `Crlf` (`1`), `Comma` (`2`)

### 8.1 Script-Session & Terminal Options

| Option | Type / Values | Notes |
| --- | --- | --- |
| `AutoStop` | `0`/`1` (`Off`/`On`) | Stop script automatically on carrier loss. **Reset to `0` (Off) at start of every script.** |
| `ScriptEcho` | `0`/`1` (`Off`/`On`) | When `0`, incoming remote text is hidden from screen. **Reset to `1` (On) at start and end of script.** (v4.20+) |
| `AltKeys` | `0`/`1` (`Off`/`On`) | When `0`, disables Alt/hotkeys during script. **Reset to `1` (On) at start and end of script.** (v4.20+) |
| `Terminal` | `0`–`5` / token | `TTY`/`ANSI`/`VT52`/`VT102`/`AVATAR`/`PRISM` |
| `LocalEcho` | `0`/`1` | Echo typed/sent chars locally |
| `AddLineFeed` | `0`/`1` | Append LF after received CR |
| `AddReturn` | `0`/`1` | Append CR after received LF |
| `AutoWrap` | `0`/`1` | Wrap text at column 80 |
| `DestBs` | `0`/`1` | Destructive backspace |
| `StripHighBit` | `0`/`1` | Strip bit 7 from incoming bytes |
| `Incoming` / `Outgoing` | `0`/`1` | Incoming/outgoing key translation table active |
| `Bell` | `0`/`1` | Audible bell on `^G` |
| `Music` | `0`/`1` | Interpret ANSI music sequences |
| `Capture` | `0`/`1` | Capture incoming text to backscroll buffer |
| `ScreenSaver` | `0`–`99` | Screen saver timeout (minutes) |
| `Printer` | `0`/`1` | Echo received data to printer |

### 8.2 Communications, Dialing, Pacing & Transfer Options

| Option | Type / Values | Notes |
| --- | --- | --- |
| `Connection` | `0`–`3` / token | `Modem`/`Computer`/`Fossil`/`BIOS` |
| `Port` | `1`–`8` | COM port |
| `Baud` | `300`–`115200` | Serial baud rate |
| `Data` | `7` / `8` | Data bits |
| `Parity` | `0`–`4` / token | `None`/`Odd`/`Even`/`Space`/`Mark` |
| `Stop` | `1` / `2` | Stop bits |
| `RtsCts` / `XonXoff` | `0`/`1` | Hardware / software flow control |
| `DialList` | `STRING` | Space-separated dial entry list |
| `DialAttempt` | `0`–`999` | Max dial attempts (`0` = unlimited) |
| `DialPause` / `DialTime` | `0`–`999` | Seconds between dials / per dial attempt |
| `AutoRedial` / `MultiLine` | `0`/`1` | Redial remaining list on drop / discard same-board lines |
| `Prefix` / `Suffix` | `1`–`4` | Dialing prefix / suffix slot |
| `ConfirmHangUp` | `0`/`1` | Prompt before manual hangup |
| `CharPacing` / `LinePacing` | `0`–`99` | Paste/ASCII upload delay (tenths of a second) |
| `ExtendedPacing` | `0`–`99` | `PUT`/macro inter-character delay (tenths of a second) |
| `PaceChar` | `0`–`255` | ASCII char waited before pasting each line (`0` = off) |
| `ExpandBlankLine` | `0`/`1` | Expand blank pasted lines to single space |
| `zASCII` / `zAutoDownload` / `zRecovery` | `0`/`1` | Zmodem ASCII mode, auto-download, crash recovery |
| `GuessFile` / `GuessInitial` | `0`/`1` | Filename / quote-initial guessing |
| `QuoteString` | `STRING` | Reply quote prefix string (v4.11+) |
| `Tag` | `0`–`2` / token | File tag separator (`Space`/`Crlf`/`Comma`) |

### 8.3 Directories, Logging, Alarm & DOS Shell Options

| Option | Type / Values | Notes |
| --- | --- | --- |
| `DirTelemate`, `DirDownload`, `DirUpload`, `DirScript`, `DirLog`, `DirImage`, `DirEdit`, `DirView`, `DirWrite` | `STRING` | Directory paths |
| `LogFilter` / `LogHeading` / `UsageLog` | `0`/`1` | Strip ANSI from log / write log header / write `TM.USE` |
| `AlarmTime` / `AlarmSound` / `ExtAlarm` | `0`–`999`, `0`–`999`, `0`/`1` | Alarm dialog duration, sound duration, external alarm |
| `DateFormat` | `0`–`8` | UI date display format (does **not** affect `DATE` in scripts) |
| `SwapToEms` / `SwapToDisk` / `MaxDosShell` | `0`/`1` | DOS shell memory swapping |

### 8.4 Read-Only `QUERY` Connection-Entry Options

These 6 options are accepted by `QUERY` (not `SET`) and inspect the currently connected phone directory entry / bookmark:

| Option | Return Type | Description |
| --- | --- | --- |
| `Board` | `STRING` | BBS / bookmark display name |
| `Phone` | `STRING` | Phone number (or `host:port` in `bbsterm`) |
| `Password` | `STRING` | Entry password field |
| `Memo` | `STRING` | Entry memo field |
| `Total` | `INTEGER` | Total connection count |
| `LastCall` | `STRING` | Last call date (`"MM-DD-YY"`) |

---

## 9. Standard Toolbox Libraries

Telemate ships three optional pure-TMScript libraries unpacked from `TOOLBOX.EXE` (used via `#include`). They are **not** built-in keywords, but appear frequently in classic scripts:

- **`TOOLBOX1.SCR`** (ANSI Video & Dual Local/Remote Echo):
  - Global flags `EchoToLocal`, `EchoToRemote`; constants `BLACK`..`WHITE` (`0`–`7`), `FGBLACK`..`FGWHITE` (`^[[30m`..`^[[37m`), `BKBLACK`..`BKWHITE` (`^[[40m`..`^[[47m`).
  - Procedures: `Echo`, `EchoInt`, `EchoColor`, `EchoBkColor`, `EchoNormal`, `EchoHiLite`, `EchoBlink`, `EchoReverse`, `EchoClearScreen`, `EchoGotoXY`, `EchoBox`, `EchoBlock`.
- **`TOOLBOX2.SCR`** (Bounded Input & Character Classification):
  - Procedures: `GetN s, n`, `InputN s, n`, `ReadN s, n`, `isalpha ch, res`, `isdigit ch, res`, `isalnum ch, res`, `iscntl ch, res`.
- **`TOOLBOX3.SCR`** (Dates, Times & `TM.FON` Phone Directory Access):
  - Global `PhoneDirectory` (default `"TM.FON"`).
  - Procedures: `ConvertDate`, `DiffDate`, `DiffTime`, `PhoneSize`, `PhoneFind`, `PhoneRead`, `PhoneWrite` (each `TM.FON` record is 131 bytes).

---

## 10. TMS.EXE Compiler, Diagnostics & `.TMS` Binary Format

### 10.1 CLI Invocation

```text
TMS [/d] [/s] filename[.scr]
```
- Compiles `filename.SCR` → `filename.TMS` (default extension `.SCR` if omitted).
- `/d`: Strict declaration mode—any undeclared variable triggers `Undeclared variable at line N`.
- `/s`: Silent mode (used internally when `TM.EXE` auto-compiles an outdated `.SCR` file).
- Prints `No error found` on success, or `Error: <message>` on failure.

### 10.2 Complete Compiler Error Catalog (Verified from `TMS.EXE`)

Every static diagnostic message in `TMS.EXE` (`0x8BEA`–`0x90F5`), so `bbsterm`'s compiler/checker can perform authentic, thorough static checking:

| Error Message | Cause / Static Check |
| --- | --- |
| `Script file not found.` | Top-level input `.SCR` file does not exist |
| `Script file not found at line %d` | `#include` target file does not exist |
| `Too many include scripts` | `#include` nesting exceeds 10 levels |
| `'"' expected at line %d` | Missing quote in `#include` directive |
| `String incomplete at line %d` | Unterminated `"..."` string before EOL/EOF |
| `Number out of range at line %d` | Integer literal outside `-2147483648..2147483647` |
| `Syntax error at line %d` | Illegal character or unexpected token (e.g. unquoted string) |
| `new line expected at line %d` | Extra tokens after end of statement on same line |
| `Identifier expected at line %d` | Expected variable/procedure name (or reserved keyword used as identifier) |
| `Undeclared variable at line %d` | Undeclared variable referenced under `/d` (strict) mode |
| `Declaration error at line %d` | Malformed `INTEGER`/`STRING` or `PROCEDURE` parameter declaration |
| `'=' expected at line %d` | Missing `=` in assignment statement |
| `',' expected at line %d` | Missing comma between arguments or option/value |
| `':' expected at line %d` | Missing `:` after `CASE` values or `OTHERWISE` |
| `')' expected at line %d` | Unclosed parenthesized expression |
| `Invalid expression at line %d` | Malformed expression or missing operator between operands |
| `Invalid sequence at line %d` | Unexpected keyword/token starting or inside a statement |
| `Invalid string operation at line %d` | Arithmetic operator (`+`, `-`, `*`, `/`) applied to a `STRING` |
| `Type mismatch at line %d` | Incompatible types in assignment, expression, or `CASE` value |
| `NUMERIC expression expected at line %d` | Built-in or operator requires `INTEGER` expression |
| `STRING expression expected at line %d` | Built-in or operator requires `STRING` expression |
| `BOOLEAN expression expected at line %d` | Condition (`IF`/`ELSEIF`/`WHILE`/`UNTIL`) or logical op requires boolean/integer |
| `Invalid option at line %d` | Unknown option name or invalid value/token in `SET`/`QUERY` |
| `Invalid parameter at line %d` | Wrong argument count, wrong type, or non-variable passed to `out` param |
| `Misplacing Exit statement at line %d` | `EXIT` used outside any enclosing `WHILE` or `REPEAT` loop |
| `Nested too deep` | `PROCEDURE` nesting exceeds 10 levels |
| `'ENDIF' expected at line %d` | Unclosed `IF` block |
| `'ENDWHILE' expected at line %d` | Unclosed `WHILE` loop |
| `'UNTIL' expected at line %d` | Unclosed `REPEAT` loop |
| `'CASE' expected at line %d` | Statement directly inside `SWITCH` before first `CASE` |
| `'ENDSWITCH' expected at line %d` | Unclosed `SWITCH` block |
| `'ENDPROC' expected at line %d` | Unclosed `PROCEDURE` definition |
| `Program Incomplete - Unexpected end of file` | EOF reached while inside an unclosed block |
| `Too many identifiers` / `Too many data` | Exceeded DOS 16-bit symbol/data pool limits |

**Runtime Errors (`TM.EXE`):**
- `Script run time error: Division by zero`
- `Script run time error: Stack overflow` (infinite recursion or excessive locals)
- `Script run time error: Out of memory`
- `Script run time error: No more data` / `Invalid data`
- `Invalid format in script file` (bad `.TMS` header or incompatible bytecode version)
- `Abort by operator` (user pressed `Alt-S` / abort key)

### 10.3 `.TMS` Compiled Binary Format (Brief Overview)

`TMS.EXE` compiles `.SCR` into a compact stack-machine p-code file:
1. **16-byte header**: `b"TMScript 3.01\x1a  "` (the `0x1A` DOS EOF lets `TYPE foo.tms` display `TMScript 3.01` cleanly).
2. **Constant / data pool**: Typed entries (4-byte descriptor followed by 32-bit little-endian integer or 2-byte length + NUL-terminated string literal).
3. **Bytecode stream**: Compact stack-VM instructions (`0x00`–`0x36` expression/control ops + built-in call opcodes, relative jump targets for `IF`/`WHILE`/`REPEAT`/`SWITCH`/`EXIT`, and frame setup/teardown for `PROCEDURE` calls).

In `bbsterm`, compiling `.SCR` directly to a Python AST (plus static type/scope/option checker) is cleaner, safer, and provides exact source line/column diagnostics without needing a binary `.TMS` emission step—while still supporting a dedicated `check` CLI command mirroring `TMS [/d]`.

---

## 11. Annotated Real-World Example Scripts

### 11.1 Auto-Login to a MajorBBS / Worldgroup or Wildcat BBS

Demonstrates `SET AutoStop, On`, `WHEN` asynchronous prompt handlers, `WHENIDLE` stall recovery, `WAITFOR`, `PUT`, and the `^&` password macro:

```tms
; Auto-login script for a MajorBBS / Wildcat-style BBS
STRING UserID
INTEGER SkipBulletins

UserID = "SysopHandle"
SkipBulletins = 1

SET AutoStop, On              ; abort automatically if TCP/carrier drops
WAITFOR 30                    ; default 30-second timeout

IF SkipBulletins
    WHEN "Press [Enter]", "^M"
    WHEN "Press ENTER", "^M"
    WHEN "(N)onstop", "N^M"
    WHEN "More [Y/n]", "N^M"
ENDIF

WHENIDLE 8, "^M"              ; nudge stalled banner after 8s idle

WAITFOR "User-ID:", "First Name:", "Login:"
IF NOT FOUND
    PRINT "Login prompt timed out."
    STOP
ENDIF
DELAY 3                       ; 0.3s settle delay
PUT UserID                    ; sends UserID + CR

WAITFOR "Password:", 15
IF NOT FOUND
    PRINT "Password prompt timed out."
    STOP
ENDIF
PUT "^&"                      ; sends bookmark password + CR

WHENIDLE 0, ""                ; disable idle nudge once logged in
WAITFOR "Main Menu", "Command:", 60
IF FOUND
    WHEN "Press [Enter]", ""  ; cancel login-only WHEN triggers
    WHEN "Press ENTER", ""
    ALARM "Logged in — your turn!"
ENDIF
```

### 11.2 Multi-Branch Front-End Mailer & Menu Automation

Modeled on Telemate's bundled `DCI.SCR`: loops with multi-string `WAITFOR` and `SWITCH FOUND` to navigate variable banners/prompts until reaching the target menu:

```tms
; Handle variable mailer front-end banners before reaching login prompt
SET AutoStop, On

FOUND = 0
WHILE FOUND < 5
    WAITFOR "Press ESC twice", "BinkleyTerm", "Continue? [Y]/n", "ANSI graphics", "Enter Name:", 60
    IF NOT FOUND
        PRINT "Timed out waiting for BBS banner."
        HANGUP
        STOP
    ENDIF
    SWITCH FOUND
        CASE 1, 2:
            DELAY 5           ; 0.5s pause
            PUT "^[^[",       ; send two ESC keys (no CR)
        CASE 3:
            PUT "Y"           ; confirm prompt + CR
        CASE 4:
            PUT "Y"           ; enable ANSI + CR
        CASE 5:
            PUT "Jane Doe"    ; send username + CR
    ENDSWITCH
ENDWHILE

WAITFOR "Password:", 15
IF FOUND
    PUT "^&"
ENDIF
```

### 11.3 Structured Script with `PROCEDURE`, Pass-by-Reference & File I/O

Demonstrates `PROCEDURE`, reference vs. value passing, string built-ins (`STRPOS`, `SUBSTR`, `CONCAT`), and single-handle file I/O:

```tms
; Read key=value pairs from a config file and display them
STRING Line, Key, Val
INTEGER SepPos

PROCEDURE SplitKV STRING raw, outKey, outVal
    INTEGER p, totalLen
    STRPOS raw, "=", p
    IF p > 0
        LENGTH raw, totalLen
        SUBSTR raw, 1, p - 1, outKey
        SUBSTR raw, p + 1, totalLen - p, outVal
    ELSE
        outKey = raw
        outVal = ""
    ENDIF
ENDPROC

OPEN "mybbs.cfg"
IF NOT SUCCESS
    PRINT "Could not open mybbs.cfg"
    STOP
ENDIF

READ Line
WHILE SUCCESS
    IF Line <> ""
        SplitKV (Line), Key, Val   ; (Line) passed by value; Key & Val by reference
        PRINT Key, " => ", Val
    ENDIF
    READ Line
ENDWHILE
CLOSE
```

---

## 12. Implementation Notes for `bbsterm`

`bbsterm` (`src/bbsterm/`) is a zero-dependency, pure-Python 3.10+ Telnet/TCP client built around a single-threaded `select.select([sock, stdin_fd, winch_r])` event loop (`client.py`), a streaming CP437 + VGA Truecolor filter (`ansi.py`), Telnet IAC negotiation (`telnet.py`), and JSON bookmarks (`bookmarks.py`).

### 12.1 Recommended Module Architecture

```text
src/bbsterm/script/
├── __init__.py
├── lexer.py       # Tokenizer: comments, 8-char ident norm, ^A-^Z/^[ string escapes, #include
├── parser.py      # Recursive-descent parser -> typed AST with file/line spans
├── checker.py     # Static analyzer (TMS [/d] semantics: types, scopes, out-params, options)
├── runtime.py     # Cooperative step/event-driven interpreter integrated with client.py select()
└── session.py     # Adapter bridging script I/O to socket, AnsiVgaFilter, stdin/stdout, bookmarks
```

### 12.2 Integrating with `client.py`'s Event Loop (Cooperative, Non-Blocking)

A script must **never** call blocking `time.sleep()` or `sock.recv()` in a way that freezes incoming BBS rendering, `SIGWINCH` NAWS updates, or `Ctrl-]` aborting. Instead:
- Run the interpreter as a **Python generator** (or cooperative state machine) that yields wait requests (`WaitFor(patterns, deadline)`, `Delay(deadline)`, `WaitUntil(target_time)`, `WaitKey()`, `WaitRemoteLine()`), while `client.py`'s `select.select(rlist, [], [], timeout)` uses the shortest active deadline (including `WHENIDLE` timer and `~` half-second `PUT` pauses)!
- On every incoming payload chunk from `sock`:
  1. Strip Telnet IAC bytes (`telnet.feed(data)`).
  2. Feed to session log (`log_fp` if `LOGGING == 1`).
  3. Feed to `AnsiVgaFilter` and write to `stdout_fd` (unless `ScriptEcho == 0`).
  4. Feed incoming bytes into the script engine's **ring/rolling match buffer** to evaluate active `WHEN` triggers and any pending `WAITFOR` / `GET` / `GETCH`.
- **ANSI-aware `WAITFOR` / `WHEN` matching**: Modern BBSes frequently inject ANSI SGR color codes right in the middle of prompts (e.g., `\x1b[1;33mPass\x1b[0;37mword:`). Feeding an **ANSI-CSI-stripped, CP437-decoded text stream** into `WAITFOR` and `WHEN` (while still letting `GET`/`GETCH` see raw bytes or configurable text) avoids subtle match failures on colorful MajorBBS/Synchronet/Mystic prompts!
- **Aborting a running script**: Pressing `Ctrl-]` (or an escape-menu `s` key) should cleanly abort an active script with `Abort by operator`, restore `ScriptEcho = 1`, release `CLEAR KEY` capture, and leave the user in the live interactive session.

### 12.3 DOS Telemate → `bbsterm` Feature Mapping

| Telemate Feature | `bbsterm` Mapping |
| --- | --- |
| `CONNECTED` | `1` while TCP socket is open (or 1-based bookmark index if connected via bookmark); `0` after disconnect/EOF |
| `DIAL "name"` / `DIAL` | Connect (or reconnect) to a named bookmark or `host:port`; set `CONNECTED` |
| `HANGUP` / `PUT "^#"` / `PUT "^*"` | Close active TCP socket cleanly; set `CONNECTED = 0` |
| `PUT "^("`, `PUT "^)"`, `PUT "^%"` | `^%` → Telnet `IAC BRK` (`\xFF\xF3`) in Telnet mode; `^(` / `^)` → no-op |
| `PUT "^&"` / `QUERY Password` | Optional `"password"` field on bookmark in `bookmarks.json` (or `--script-password` / env var so secrets stay out of `.SCR` files) |
| `PUT "^$"` / `QUERY Memo` | Optional `"memo"` field on bookmark |
| `QUERY Board` / `Phone` / `Total` / `LastCall` | Bookmark name, `host:port`, connection counter, last-connected date (`"MM-DD-YY"`) |
| `PRINT` | Write to `stdout_fd` through `AnsiVgaFilter` (so `^[[33m` and CP437 box art from `TOOLBOX1.SCR` render with authentic VGA colors!) |
| `AT col, row` | Emit `\x1b[{row+1};{col+1}H` (converting Telemate's 0-based coordinates to ANSI 1-based) |
| `CLEAR TEXT` | Emit `\x1b[0m\x1b[2J\x1b[H` and reset `AnsiVgaFilter` attributes |
| `WHEREX` / `WHEREY` / `WIDTH` / `HEIGHT` | `WIDTH`/`HEIGHT` from `get_term_size()`; track local cursor position or query CPR |
| `INPUT` / `INPUTCH` / `CLEAR KEY` | Divert `stdin_fd` bytes into script queue until `CLEAR KEY` (or script exit) |
| `LOGON` / `LOGOFF` / `LOGPAUSE` / `LOGRESUME` / `LOGGING` | Manage `client.py`'s `log_fp` (`LOGGING` = `0` closed, `1` active, `2` paused) |
| `ALARM [msg]` | Ring terminal bell (`\x07`) and show inline status banner (Enter → `SUCCESS = 1`, Esc/timeout → `SUCCESS = 0`) |
| `SET` / `QUERY` hardware options (`Baud`, `Port`, `Parity`, `Data`, `Stop`, `RtsCts`, `XonXoff`, `SwapToEms`, `SwapToDisk`, etc.) | Store and return values in an option dict as harmless no-ops so classic `.SCR` scripts run unmodified |
| `SET` / `QUERY` active options (`AutoStop`, `ScriptEcho`, `LocalEcho`, `Bell`, `ExtendedPacing`, `LogFilter`, `DirScript`, `DirLog`, `DirDownload`) | Wire directly into `bbsterm` session state |
| `DOS [cmd]` | **Disabled by default for security** (fail with a clear message unless user explicitly passes `--allow-shell`) |
| `SEND` / `RECEIVE` | Optional integration with external `sz`/`rz` (`lrzsz`) over the socket, or clear `SUCCESS = 0` unsupported notice |
| `SCRIPT "name"` | Chain execution to `name.scr` (or `name.tms` source) in `DirScript` or current directory |
| `EXITTELEMATE [code]` | Disconnect cleanly, restore terminal `termios`, and exit process with `code` |

### 12.4 Suggested `bbsterm` CLI Surface

```bash
# Run a script on connect (or auto-run a bookmark's configured "script" field)
bbs mybbs --script login.scr
bbs bbs.example.com:4003 --script login.scr

# Static check / lint a script (mirrors TMS.EXE [/d])
bbs --check login.scr             # standard TMScript checks
bbs --check --strict login.scr    # mirrors TMS /d (undeclared variables are errors)
```

- **File extension handling**: Accept both `.scr` and `.tms` source files. If a file starts with the 14-byte compiled binary header `b"TMScript 3.01\x1a"`, report clearly that it is a compiled DOS `.TMS` bytecode file and prompt the user to pass the `.SCR` source file instead.
- **Zero dependencies**: Lexer, parser, static checker, and cooperative interpreter use only the Python standard library (`os`, `re`, `select`, `time`, `datetime`, `pathlib`, `fnmatch`, `dataclasses`), preserving `bbsterm`'s zero-dependency philosophy.
