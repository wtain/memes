# Meme Browser — Android Client

Native Android client for the Meme Browser backend API. Supports searching, browsing, and managing memes across multiple backend environments.

## Features

- Search memes with the same query syntax as the web app
- Infinite-scroll paginated results grid
- Full-screen pinch-to-zoom / pan image view
- Mark / unmark memes as flagged (persisted via API)
- Save memes to `Pictures/MemesBrowser` gallery folder (no permissions required on Android 10+)
- Share memes via the system share sheet
- Switch between backend environments (General / IT / Metal) with per-environment health indicators
- Add, edit, and remove custom backend environments
- Thumbnail and image caching (OkHttp disk cache, honours immutable server headers)

## Requirements

- Android Studio Hedgehog (2023.1.1) or newer
- Android SDK 35
- Min SDK 29 (Android 10)
- JDK 17

## Opening the project

1. Clone the repo
2. In Android Studio: **File → Open → select the `AndroidClient` folder**
3. Let Gradle sync complete
4. Run on a device or emulator

> The app uses `android:usesCleartextTraffic="true"` to allow plain HTTP connections to local backend instances.

> Debug builds also trust user-installed CAs (`app/src/debug/res/xml/network_security_config.xml`), so a phone with the
> local staging stack's root CA installed can reach it over HTTPS (see `deploy/staging/README.md`, "Open it"). Release builds
> trust the system CAs only and log no HTTP traffic (the OkHttp logs of the API and upload clients are debug-only, credential
> headers redacted).

## Tech stack

| Concern | Library |
|---|---|
| UI | Jetpack Compose + Material 3 |
| Navigation | Compose Navigation |
| State | ViewModel + StateFlow |
| HTTP | Retrofit 2 + OkHttp 3 |
| JSON | kotlinx.serialization |
| Images | Coil 2 (shares OkHttp client) |
| Zoom / pan | Telephoto |
| Persistence | DataStore Preferences |
| DI | Hilt |

## Architecture

```
app/
└── src/main/
    ├── data/
    │   ├── api/          # Retrofit service + UrlProvider (dynamic base URL)
    │   ├── model/        # DTOs (GENERATED — see below)
    │   ├── repository/   # MemeRepository, EnvironmentRepository
    │   └── store/        # DataStore helpers
    ├── di/               # Hilt modules
    ├── ui/
    │   ├── search/       # Search screen + ViewModel
    │   ├── detail/       # Meme detail screen + ViewModel
    │   ├── environment/  # Environment manager screen + ViewModel
    │   └── theme/        # Material 3 dark theme
    └── util/
        ├── MediaStoreHelper.kt   # Save to gallery via MediaStore API
        └── ShareHelper.kt        # FileProvider-based share intent
```

The base URL for all API calls is held in a singleton `UrlProvider`. An OkHttp interceptor rewrites the host on every request, so switching environments takes effect immediately without recreating Retrofit.

## Testing

### Unit tests (JVM — no device needed)

Tests for all three ViewModels using [MockK](https://mockk.io/) and [Turbine](https://github.com/cashapp/turbine) for Flow assertions.

```bash
# From AndroidClient/
gradle :app:testDebugUnitTest
# Report: app/build/reports/tests/testDebugUnitTest/index.html
```

Coverage:
| Test class | What's covered |
|---|---|
| `SearchViewModelTest` | Initial load, pagination, facet toggle, 400 ms debounce, error state, health status |
| `MemeDetailViewModelTest` | Load meme, optimistic flagged toggle, rollback on API failure, error clear |
| `EnvironmentViewModelTest` | CRUD delegation to repository, per-URL health check result |
| `DefaultEnvironmentsTest` | Release and debug built-in server lists, initial base URL |
| `EnvironmentDefaultsMigrationTest` | Upgrade to the production defaults: fresh install, updated install, stored list and selection |

### Instrumented tests (Compose — requires emulator or device)

Compose UI tests for all three screens. ViewModels are created directly with MockK-backed repositories — no Hilt wiring needed.

```bash
# From AndroidClient/
gradle :app:connectedDebugAndroidTest
# Report: app/build/reports/androidTests/connected/index.html
```

Coverage:
| Test class | What's covered |
|---|---|
| `SearchScreenTest` | Search bar, settings icon, grid rendering, flagged badge, cell click, text input |
| `MemeDetailScreenTest` | Back button, save/share/flag action buttons, flagged state toggle |
| `EnvironmentManagerScreenTest` | Environment list, FAB, add dialog, edit dialog, URL display |

### CI

GitHub Actions runs both jobs on every push/PR that touches `AndroidClient/**` or `shared/schemas/**`:

- **Unit tests** — `ubuntu-latest`, no emulator, ~2 min
- **Instrumented tests** — `ubuntu-latest` + KVM + API 29 x86_64 emulator, ~15 min; skipped on draft PRs

See `.github/workflows/android-ci.yml`.

## Code generation — Kotlin DTOs

Data classes in `data/model/Models.kt` are **generated** from the canonical JSON Schema files in `shared/schemas/`. Do not edit `Models.kt` by hand.

### Regenerate

```bash
# From repo root
python AndroidClient/scripts/generate_dtos.py
```

### How it works

`AndroidClient/scripts/generate_dtos.py` reads every `*.schema.json` in `shared/schemas/` (excluding the `all.schema.json` aggregator), resolves `$ref` cross-references, sorts schemas by dependency depth, and emits a single `Models.kt` with `@Serializable` data classes.

Type mapping:

| JSON Schema type | Kotlin type |
|---|---|
| `string` | `String` |
| `number` (field named `id`, `limit`, …) | `Int` |
| `number` (other) | `Float` |
| `boolean` | `Boolean` |
| `array` of `$ref T` | `List<T>` |
| `array` of `string` | `List<String>` |

Fields absent from `required[]` are emitted as nullable with `= null`.

`HealthResponse` is appended manually at the bottom of the script — it is an API-only utility type not represented in the shared schemas.

### Adding a new schema type

1. Add `yourtype.schema.json` to `shared/schemas/`
2. Reference it from `all.schema.json` if needed
3. Run the generator: `python AndroidClient/scripts/generate_dtos.py`
4. Commit both the schema and the regenerated `Models.kt`

## Debug and release side by side

A debug build installs as its own app, `com.memebrowser.app.debug` ("Meme Browser (debug)", version name ending `-debug`), so it
sits next to the release app (`com.memebrowser.app`) and each keeps its own environments and sign-in. Google sign-in on a debug
build needs the Android OAuth client for `com.memebrowser.app.debug` (`deploy/prod/README.md`, "Google sign-in").

The debug app's launcher icon carries a red "DEBUG" band (`app/src/debug/res/`). Updates follow two channels: every Android
release (`android-release.yml`) publishes the release APK under `android-vX.Y.Z` and the debug APK of the same commit as a
pre-release under `android-debug-vX.Y.Z`. The in-app update check (`UpdateManager`, `BuildConfig.UPDATE_TAG_PREFIX`) of a release
build only looks at `android-v` tags and that of a debug build only at `android-debug-v` tags, so each app only ever offers its own
kind of APK.

The version code of both is derived from the tag (`scripts/version_code.py`: `major*1000000 + minor*1000 + patch`), so it is above 1,000,000. A CI artifact (version code = run number) or a local build (1) cannot be installed over a published release or debug pre-release: Android refuses the downgrade, so uninstall first or use `adb install -r -d`.

## Default environments

| Name | Release app | Debug app |
|---|---|---|
| General (selected at first) | `https://general.ramiz.fyi` | `http://192.168.1.118:8082` |
| IT | `https://it.ramiz.fyi` | `http://192.168.1.118:8083` |
| Metal | `https://metal.ramiz.fyi` | `http://192.168.1.118:8081` |

Production sign-in is invite-only, and each environment has its own accounts.

A release install from before the production defaults keeps its servers and its selection: the production entries are added
in front, and the old dev entries can be deleted (`EnvironmentDefaultsMigration`). The two kinds have the same names and are
told apart by the address; saved memes of both go to the same gallery folder (`Pictures/MemesBrowser-<name>`).

Nothing carries over from one server to another: sign-in, the sync album and the upload history are per environment, so after
switching to a production entry you sign in, pick the album again, and sync sends its photos again.

These can be edited in the app's Environment Manager screen (gear icon in the search toolbar). Custom environments can also be added and deleted.