# Haven Lighting Part 3

A Home Assistant integration for Haven Lighting cloud-connected landscape lighting, maintained by **[Geoffrey Pinski (@pinskig)](https://github.com/pinskig)** with development and review assistance from **ChatGPT and Codex**.

This project was forked from [Stephen Crescenti's Haven Lighting Redux](https://github.com/screscenti/hass-haven-lighting-redux) on **April 19, 2026**. Redux supplied the 2025 Haven API rewrite and built on [Mickey Schwab's original integration](https://github.com/mickeyschwab/haven-hass). Part 3 builds on that foundation with shared polling, account-wide request protection, safer state and device handling, and automated regression coverage. The [development history](#ai-assisted-development-since-the-fork) records the changes made since the fork.

**Current integration version: 1.0.25** · **Home Assistant: 2024.1.0 or later** · **Installation: HACS custom repository**

[Features](#features-and-current-scope) · [Installation](#installation-and-configuration) · [Request handling](#polling-and-request-handling) · [Automations](#automations) · [Troubleshooting](#troubleshooting) · [Change history](#ai-assisted-development-since-the-fork) · [Development tests](#development-tests)

**New in 1.0.25** — With automatic polling disabled, you can still send Off if the connection drops during the status check after a successful On. Legacy migrations now require clear controller ownership. Lights and preset selectors share device discovery and rename work.

## Features and current scope

The integration discovers the Haven account's **default location** and exposes its zones and Haven app groups as Home Assistant light entities. It uses cloud polling; a working Haven account and internet connection are required.

| Capability | Behavior |
| --- | --- |
| Zones and groups | Control zones and groups separately, including targets whose numeric IDs overlap. Individual fixtures outside those zone/group records are not exposed separately. |
| Power | Turn zones and groups on or off. |
| Brightness | Home Assistant brightness is mapped to **10 nonzero Haven levels**; zero turns the target off. |
| RGB color | RGB input selects an exact verified swatch or exact legacy RGB input when available; otherwise it selects the nearest of **32 verified app swatches**. Exact RGB white `[255, 255, 255]` selects a white preset instead; see below. The API receives a preset ID, not RGB. |
| White temperature | Selects the nearest configured preset: **2700, 3000, 3500, 3700, 4000, 4400, 4700, or 5000 K**. |
| Exact white presets | Each zone/group has a **White temperature** dropdown with those eight choices. Selecting one sends its exact Haven color ID and turns the target on. |
| Exact named colors | Each zone/group has a **Color preset** dropdown with 37 named static colors, including **Fire, Sunset, and Ocean**. Selection sends the exact Haven color ID and turns the target on. |
| Native patterns | **All Colors, Warm Colors, Cool Colors, Christmas, July 4th, and Halloween** are recognized in reported inventory. Positive rate values already reported by inventory are available read-only. Pattern selection and rate controls are not implemented because their write contract remains unverified. |
| Inventory changes | New zones/groups appear on later refreshes, including after an initially empty inventory. Missing targets retain their registry entries and become unavailable. |
| State reporting | Validated snapshots distinguish static colors, white presets, and native patterns, with power and brightness. Unchanged polls avoid redundant Home Assistant state writes. |

Neither dropdown specifies brightness. If the light is off, Home Assistant can apply a [default light profile](https://www.home-assistant.io/integrations/light/#default-turn-on-values) that sets brightness when the light turns on. Without a brightness override, the preset keeps the existing level.

Discovery currently uses the account's default location; it does not enumerate every location or provide a location selector. The brightness and color mappings above describe this integration's API controls, rather than continuous dimming or arbitrary RGB output.

The palette is not discovered from each device's capabilities. White requests use Haven's existing white preset IDs through `SetColor`; the integration does not substitute RGB white or claim an arbitrary-Kelvin API. A request for **3200 K**, for example, maps to **3000 K**, which is the temperature subsequently reported to Home Assistant. Fixed-white and other products may have different capabilities; the current inventory responses do not establish a per-model capability contract.

The white IDs were checked against the Haven `colorDefinitions` response captured during the maintainer's Homey work on **May 26, 2025**. Version 1.0.14 corrects preset **6** from the inherited **4100 K** label to **4400 K**, without changing its numeric ID. This also corrects nearest-preset rounding: a 4100 K request now selects 4000 K. An exact midpoint selects the lower temperature.

Version 1.0.15 corrects the inherited classification of **Fire, Sunset, and Ocean**: they are static colors. The misleading light effect dropdown is hidden. Their existing `effect:` action arguments remain accepted as compatibility aliases so saved automations continue to select the same numeric IDs.

## Installation and configuration

1. Open **HACS** in Home Assistant and open **Custom repositories**.
2. Add `https://github.com/pinskig/hass-haven-lighting-part3` with category **Integration**.
3. Download **Haven Lighting Part 3**, then restart Home Assistant.
4. Go to **Settings → Devices & Services → Add Integration**.
5. Search for **Haven Lighting Part 3** and enter your Haven account email and password.
6. After setup, zones and groups from the default location appear as light entities with companion **White temperature** and **Color preset** controls on each device.

Setup prevents duplicate active entries for the same normalized email address. If credentials expire, use the integration's reauthentication prompt to update them.

### Updating an existing installation

For a published update, download or redownload the latest repository version in HACS. For a local test ZIP, back up your current integration and copy the enclosed `custom_components/haven` folder into your Home Assistant configuration directory. Fully restart Home Assistant, then check for **1.0.25** in Haven diagnostics.

The registry migration introduced in 1.0.7 gives targets identifiers that distinguish their account, location, and zone/group type. When a legacy target's identity can be established, migration preserves its entity ID, device ID, custom names, and area assignments. Existing automations retain their references for successfully migrated targets. Migration also handles a legacy target that first reappears after setup.

A legacy controller must belong exclusively to this entry and its Haven identifiers must agree on the account and location. If the parent is missing, ambiguous or owned by another entry, Haven keeps the original record and may create a separate light. Check the affected automation references before switching to the new light. Setup also checks ownership of current devices, lights and both preset selectors before changing the registry. If another entry owns a current target, resolve the duplicate entry before retrying setup.

If a conflict first appears during a later inventory refresh, Haven skips the affected target and logs a warning. Other lights continue working and unrelated new targets still appear. The integration retries discovery when the conflicting registry record changes.

Version 1.0.7 began saving provider cooldowns to disk. The first upgrade from an earlier version cannot reconstruct a cooldown that existed only in the previous process's memory. Once saved, deadlines survive integration reloads and Home Assistant restarts.

### Selecting white

Open **Settings → Devices & Services → Haven Lighting Part 3**, choose the zone/group device, and use **White temperature**. The dropdown selects an exact preset, avoiding intermediate slider values and white-looking selections on the RGB wheel:

| White temperature | Haven color ID |
| --- | --- |
| 2700 K | 1 |
| 3000 K | 2 |
| 3500 K | 3 |
| 3700 K | 4 |
| 4000 K | 5 |
| 4400 K | 6 |
| 4700 K | 7 |
| 5000 K | 8 |

Selecting white uses the linked light’s temperature action and normally sends **SetColor → On**. If Home Assistant supplies a nonzero default brightness, Haven sends **Brightness → SetColor** because the brightness command also powers on the light. Keep the linked light enabled. The dropdown reports an error if that light is disabled or missing.

The dropdown follows the shared reported preset, including changes made in the Haven app. It is **unknown** while a nonwhite color, native pattern, or unrecognized preset is selected, and **unavailable** when its target disappears or the coordinator is unavailable. It does not remember an old white choice as though it were still active.

The existing temperature slider remains supported and snaps to the nearest preset. Exact RGB white `[255, 255, 255]` now retains the white preset active when the command executes, or selects **2700 K** when coming from a color, native pattern, or unknown preset. Other RGB values use color approximation: near-white RGB is not a reliable way to request a particular white temperature. Use the dropdown or an explicit `color_temp_kelvin` action for that purpose.

### Selecting named colors

Use the device's **Color preset** dropdown to select a static color directly. It shows the 32 solid colors in the recovered Haven app palette order, followed by five legacy choices. The current app screenshots match the May 30, 2025 provider definitions. Display order and command ID are different: Orange is the fourth solid tile, but its ID is 39.

| Color | Haven ID | Color | Haven ID |
| --- | --- | --- | --- |
| Red | 11 | Aqua | 55 |
| Fire | 12 | Sky | 45 |
| Pumpkin | 13 | Water | 46 |
| Orange | 39 | Light Blue | 48 |
| Sunset | 17 | Sapphire | 47 |
| Merigold | 16 | Deep Blue | 25 |
| Lemon | 40 | Royal Blue | 57 |
| Yellow | 18 | Orchid | 50 |
| Lime | 19 | Purple | 27 |
| Light Green | 20 | Lavender | 28 |
| Pale Green | 41 | Lilac | 51 |
| Apple Green | 56 | Pink | 29 |
| Emerald | 42 | Bubblegum | 52 |
| Green | 21 | Flamingo | 53 |
| Sea Foam | 22 | Hot Pink | 30 |
| Artic | 44 | Deep Pink | 54 |

Five previously supported options remain available: **Amber** (14), **Tangerine** (15), **Turquoise** (23), **Ocean** (24), and **Violet** (26). Existing named actions retain their IDs. Colors are based on the recovered palette, not on per-device capability discovery.

A reported solid RGB swatch now matches its exact Haven ID when restored from a Home Assistant scene. Exact legacy RGB inputs still select their original IDs. For an arbitrary RGB value from Home Assistant's color wheel, the integration chooses the closest verified solid swatch by squared RGB distance, with equal distances resolved by app order. This can change the result of non-exact inputs from older releases. For instance, RGB `[255, 95, 0]` now snaps to Orange (39). An exact RGB white request still goes through the white preset path instead.

The selector uses the same linked light service, credentials, request budget, and polling as White temperature. Both selectors follow the single current preset: while white is active, Color preset is unknown; while a static color is active, White temperature is unknown. Ocean remains selectable by name, but no verified RGB swatch was available for it; see the scene guidance below.

### Native patterns

The Haven app's Pattern tab lists **All Colors**, **Warm Colors**, and **Cool Colors**, with a separate rate control. The recovered settings map those names to **35**, **33**, and **34**, respectively. The recovered settings also identify the holiday patterns **Christmas (36)**, **July 4th (37)**, and **Halloween (38)**. The December app screenshots show the standard three patterns; the holiday names are retained for inventory reporting, not advertised as controls. Those IDs identify inventory state; they do not establish a working pattern/rate command. The recovered older pattern attempt returned `success: false`, and the reviewed upstream projects do not supply a verified replacement.

While a zone or group is on and inventory reports one of these patterns with a valid positive `patternSpeed`, its Home Assistant light exposes `haven_reported_pattern_rate`. This is the raw provider value, not a control: the integration does not infer units or convert it to the Haven app's minutes/seconds inputs. The attribute is absent if the field is missing, zero, or invalid, the target is off, or a solid preset is reported. It uses the existing inventory calls and makes no additional requests.

Use the Haven app to select or configure native patterns for now. Part 3 reports their names when inventory returns those IDs, but rejects requests to start them rather than claiming success. `effect: "off"` is only a compatibility reset for the old static-color aliases; it does not represent a verified native-pattern stop command.

## Polling and request handling

### Shared updates

One Home Assistant coordinator serves all entities for a discovered location. Background refreshes default to **once every five minutes**. A healthy refresh makes **one GET request** for compatible locations (about **12 background requests per hour** per coordinator). Legacy inventory uses two GETs (about **24 per hour**). Overlapping refreshes share the result instead of independently polling for every entity.

Successful commands update the addressed target's cached state and request a shared refresh after a **five-second debounce window**. That refresh lets related zones and groups catch up with the server. Network delays and provider cooldowns can extend the wait. Polling continues while lights are off or the inventory is empty. With the default cadence, changes made outside Home Assistant may take about five minutes to show up. Authentication, discovery, commands, and post-command refreshes add traffic beyond the normal background polling.

Light commands accept an empty successful HTTP response as an acknowledgment, including HTTP 200, 202, and 204. Acknowledgment updates the cached state; it does not prove the physical lights have finished changing. The scheduled inventory refresh reconciles the state reported by Haven. Version 1.0.13 also rejects an explicit JSON `success: false` in a command result object or top-level result list, even when HTTP itself succeeded. It does not infer a complete response schema from this field. Nonempty malformed responses remain errors, and authentication and inventory requests still require valid response data.

Haven validates inventory before publishing a new snapshot. A failed refresh preserves the previous snapshot and normally marks entities unavailable. If automatic polling is disabled and a connection or transfer error interrupts the automatic check after a successful command, the controls remain available. The displayed state reflects the acknowledgment and may be stale. The last successful inventory timestamp stays unchanged. After connectivity returns, manually refresh the light to confirm its reported state. An authentication failure, invalid inventory or confirmed removal still affects availability.

Command batches cannot interleave with location polling. If a later command fails after an earlier command was acknowledged, the accepted changes remain visible and Home Assistant reports the failure.

Cancelling an action while it waits for the coordinator lock sends no command. Once the integration has submitted a batch, the lights may still change. Home Assistant waits for the result, publishes acknowledged changes, and then reports the cancellation. A successful batch still schedules the shared refresh. Cancellation never resends a command.

Failed command batches preserve the existing refresh schedule, including when brightness succeeds before color fails. Accepted changes are published without resetting the polling timer or canceling a pending refresh. Repeated failures therefore do not keep postponing that state check. These scheduled reads still respect the account's provider cooldown.

### Rapid adjustments and the color-temperature marker

Rapid color or temperature selections can queue faster than the account budget permits the corresponding `SetColor` and `On` requests. Deterministic tests reproduce older selections completing after newer selections have already been submitted. The observed 1.0.12 log contained successful HTTP responses and repeated color/On sequences, but did not contain the requested Kelvin values, service contexts, or reported states needed to prove a feedback loop or identify every source of the commands.

**Haven processes each queued selection.** A prototype investigated for 1.0.13 admitted newer color intents early but changed how Home Assistant resolved a queued `light.toggle`: it could read old power state and issue On instead of Off. The release retains Home Assistant's existing service semaphore and the location/account locks. Both preset dropdowns delegate to the same light service instead of independently changing power through a second platform. A safe future coalescer must preserve the original intent of relative actions, including toggle and brightness steps, before Home Assistant converts them to absolute commands. Private coroutine inspection and global service overrides are not used.

The diagnostics below distinguish service waiting, requested values, preset mapping, optimistic acknowledgments, and later inventory state. Snapping once to a configured preset is expected; repeated movement through older selections or movement after a later inventory read requires those records to identify the cause. Later valid inventory reports remain authoritative, so genuine changes from the Haven app are not permanently hidden.

### Optional solar-aware polling

Solar-aware polling is **off by default**, including for existing installations. To opt in, go to **Settings → Devices & Services → Haven Lighting Part 3 → Configure** and turn on **Solar-aware background polling**. The change is per Haven entry, takes effect after the next successful inventory refresh, and does not reload the integration.

The interval is **five minutes** from 30 minutes before sunset through 30 minutes after sunrise, and **up to 15 minutes** in full daylight. The coordinator shortens the final daylight wait toward the evening window without polling more often than five minutes. It uses Home Assistant's configured location and timezone; no Sun entity, network lookup, or custom automation is needed. Missing or invalid solar times, including polar conditions, safely fall back to five minutes. Daytime changes made outside Home Assistant may take up to 15 minutes to show; keep this off if fixed five-minute detection is more important. This setting does not change the five-second command readback, provider cooldowns, or failure retry behavior.

### Shared account budget

Authentication, token renewal, discovery, polling, and commands use the same request gate for a normalized account email **within this Home Assistant instance**.

| Condition | Handling |
| --- | --- |
| Normal requests | Requests are serialized and start at least **one second apart**. |
| HTTP 409 | Reports the conflict as an ordinary request error, without starting an account cooldown or replaying a write. |
| HTTP 429 | Pause account requests for at least **15 minutes**. Honor a longer `Retry-After` in seconds (rounding fractions up) or as an HTTP date, even if the body never arrives. With polling enabled, Home Assistant schedules a fresh read after a rejected command. It never replays that command. |
| HTTP 503 with `Retry-After` | Honor the provider's wait even if the response body is incomplete. Leave the 429 count unchanged. |
| Request during cooldown | Rejects the call locally without sending HTTP, extending the deadline, or increasing the rate-limit counter. Commands report an error. |
| Recovery | Three consecutive successful HTTP responses reset the stored 429 count. Each 429 has the same 15-minute minimum. |
| HTTP 401 | Allows one renewal attempt. The integration retries the request only if the account ID still matches. A rejected renewal (401) or an account mismatch starts reauthentication, even for a light command with automatic polling disabled. |
| HTTP 400 from sign-in | Stops automatic setup retries for an existing entry and asks for reauthentication; new setup stays on the sign-in form. A rejected request alone does not identify whether the cause is account details, account status, or an API requirement. Other endpoints' HTTP 400 responses remain ordinary API errors. |
| Reload or restart | Preserves saved cooldown deadlines and the 429 count. Repeated errors with an unchanged account budget skip the storage save. Closing a client keeps the account budget. |

After an inventory response reports `success: false` on a verified summary or a legacy read, the coordinator keeps the previous snapshot and waits at least five minutes before the next scheduled retry. Other API refresh errors have a 60-second retry minimum. Longer provider waits take precedence. Explicit refreshes and setup attempts respect the same account cooldown. These safeguards apply within this Home Assistant instance. The Haven app and other instances can still send requests independently.

**If automatic polling is disabled**, a rejected On command does not schedule a read. If an earlier read is pending or you refresh during the cooldown, the integration keeps the last healthy state and its original inventory timestamp. When the cooldown ends, refresh the light to check its state or issue a new On command if needed.

## Automations

For an exact warm-white selection, use the existing light entity:

```yaml
action: light.turn_on
target:
  entity_id: light.front_yard
data:
  color_temp_kelvin: 2700
```

Or use the companion dropdown:

```yaml
action: select.select_option
target:
  entity_id: select.front_yard_white_temperature
data:
  option: "2700 K"
```

Replace both example entity IDs with the ones shown in your installation. The dropdown sends only its selected Kelvin value to the light service; its provider command uses the corresponding integer `colorId`.

Use `light.turn_on` with fields such as `rgb_color`, `brightness`, or `color_temp_kelvin`. For example, this action selects the nearest supported blue preset and brightness level:

```yaml
service: light.turn_on
target:
  entity_id: light.front_yard
data:
  rgb_color: [0, 0, 255]
  brightness: 128
```

For an exact named color, use the new selector:

```yaml
action: select.select_option
target:
  entity_id: select.front_yard_color_preset
data:
  option: "Fire"
```

Replace example entity IDs with your own. Existing `light.turn_on` calls using `effect: Fire`, `effect: Sunset`, or `effect: Ocean` remain supported as static-color aliases. The name of this legacy HA field does not make these Haven patterns. The selector uses the same compatibility path internally to preserve the light service's serialization.

For compatibility, `effect: "off"` without replacement RGB or Kelvin selects **2700 K white** only if the execution-time preset is Fire, Sunset, or Ocean. Other static colors and white presets are preserved. A native pattern causes a clear unsupported-operation error before sending the batch, including a combined brightness/reset request. This alias does not restore a previous color or turn the light off. Prefer an explicit white preset when the intent is white, and `light.turn_off` when the intent is power off.

Color- and temperature-only turn-on actions explicitly request power on, even if the last poll reported the target on. This handles a light switched off by the Haven app or a schedule between polls. It adds one paced request when the light was already on. A nonzero brightness command already requests power on; zero brightness turns the target off.

### Scenes and the missing Ocean swatch

New light-only scene snapshots restore captured solid presets through their exact RGB swatches. Ocean has no verified RGB value, so a new light-only snapshot containing `color_mode: rgb` with a null `rgb_color` cannot be reproduced by Home Assistant. Previously saved Ocean scenes using the legacy `effect: Ocean` attribute still work.

For Ocean, use an explicit named-color automation, or a scene that selects the color and separately specifies light power/brightness without color attributes:

```yaml
scene:
  - name: Haven Ocean
    entities:
      select.front_yard_color_preset: "Ocean"
      light.front_yard:
        state: "on"
        brightness: 128
```

The light state is needed because scene reproduction skips a selector whose option is already Ocean, even when the light is off. Do not add `color_mode` or `rgb_color` to this explicit light state. This limitation can be removed when a trustworthy Ocean swatch is available; the integration does not invent one.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Login or setup fails | Verify the account credentials. A temporary connection error can also mean a provider cooldown is active; repeated setup attempts and restarts respect the saved deadline. |
| Sign-in is rejected with HTTP 400 | For an existing entry, version 1.0.9 opens a reauthentication prompt instead of retrying automatically. Check that the same account can sign in to the Haven Lighting app, then reauthenticate in Home Assistant. This status alone does not prove the password is wrong. |
| Entities are missing | Confirm the targets are zones/groups in the account's default location. Allow the next successful refresh for new targets. Check logs for an ambiguous legacy identity or ownership conflict. |
| Updates are delayed | Normal polling is about once every five minutes. Commands schedule a debounced refresh, and rate limits can postpone all account traffic. |
| Entities become unavailable | Check the logs for authentication, connection, payload-validation, or cooldown errors. Failed refreshes retain cached data; targets absent from a successful inventory remain unavailable. |
| Credentials have expired | Complete the reauthentication prompt in Home Assistant. If a refresh reports a different account, verify the intended account in the Haven app first. The rejected command was not replayed. |
| Retired targets remain listed | Registry entries are preserved to protect customization and automation references. Remove permanently retired devices through Home Assistant when appropriate. |
| Color or brightness differs from the requested value | Check the preset and brightness mappings in the feature table. Use Color preset or White temperature for exact selection; near-white RGB selections still use color approximation. An acknowledgment or inventory ID does not prove physical output. |
| White temperature or Color preset is unknown | The active preset belongs to the other selector, is a native pattern, or is unmapped. The selectors show current state rather than remembering a stale selection. |
| Fire/Sunset/Ocean disappeared from the effect menu | Version 1.0.15 corrects their classification. Use Color preset. Existing named `effect:` actions remain compatible. |
| A new Ocean scene does not restore | Its RGB swatch is unknown. Use the explicit selector/power scene above or a named-color automation. |
| The temperature control marker moves after release | One snap to the nearest configured preset is expected. Rapid adjustments can still create a command backlog. The exact dropdown avoids continuous dragging. Capture action and poll diagnostics to distinguish queued selections from a later inventory report; physical output and the browser marker still need installation testing. |
| A light action fails with `Expecting value: line 1 column 1 (char 0)` | Version 1.0.10 fixes this error when a light command receives an empty successful response. Update and restart Home Assistant. A nonempty invalid response still fails, with an error identifying the endpoint family and HTTP status; include that message when reporting a remaining problem. |
| Logs warn that Haven uses `device_registry.devices` as a mapping | Version 1.0.11 uses the supported registry iteration on newer Home Assistant versions while retaining compatibility with older versions. This warning is separate from command-response parsing errors. |
| An API redirect is rejected | Check the configured API environment. Fixed endpoints reject redirects so login bodies are not forwarded and additional requests cannot bypass pacing. |

### Inventory request compatibility

The first check uses one summary GET plus both legacy GETs (one extra request compared with the original path). It publishes the legacy result that time and switches to one steady-state GET only if the summary contains exactly the same typed zone and group IDs. The integration validates identities, reported power, and the supported brightness scale before updating any light. Nested or standalone lights are not published as additional targets. A change in typed IDs repeats the comparison once before trusting the changed inventory. An explicitly unsupported route, incompatible summary, or mismatched identity set falls back to the two legacy inventory requests; the integration remembers that choice until the location's client is recreated. It does not fall back on authentication, rate limits, transport errors, or transient service failures. The App's summary format varies: this change does not claim support for new brightness scales or confirm physical output.

Once a summary has passed the comparison, a temporary `success: false` response keeps that verification in place. The next attempt uses one summary request again. A failed legacy response also preserves the previous snapshot, even if the response includes an empty list. A successful empty list still clears the corresponding inventory.

### Local cooldown status

The **Haven cooldown** diagnostic binary sensor shows whether the local integration is holding provider requests. Find it under **Settings → Devices & services → Entities** or add it to a dashboard. The state updates from local data only (normally within 30 seconds); it does not poll Haven. If Home Assistant polling is disabled for the entry, use `homeassistant.update_entity` on the cooldown sensor to update it locally.

The sensor attributes and the entry’s **Download diagnostics** report show the running version, the latest successful inventory read across loaded locations, the last categorized error, and the next eligible provider request. A request blocked locally leaves the original error category, source, and time intact. Inventory and error history start over when the entry reloads. A cooldown ending means requests are eligible again. Check the next successful inventory read for updated state. The report omits credentials, device IDs, and raw error text.

A network connection or transfer failure appears as `transport_error`. An explicit command rejection or malformed provider data appears as `api_error`. Authentication errors and specific HTTP statuses have their own categories. Disabling an entry while setup is waiting to retry closes the retained client. Re-enabling it starts a fresh sign-in.

### Controller health counts

The Haven cooldown entity's attributes and the redacted diagnostics download show one `controller_health` item per loaded location. It includes only the total, connected and synced counts reported by that location's inventory summary. The counts do not confirm individual light or controller behavior. `latest_inventory_read` includes a time-stamped observation from the latest compatible refresh; it is not a live connection indicator. If the integration switches to legacy requests, the latest field is empty and only a time-stamped `last_observed` sample is shown if one was captured. Invalid or missing counts are not replaced with zero. Observations are not persisted across integration reloads.

### Request diagnostics

Enable debug logging for `custom_components.haven` in Home Assistant. If configuring logging in YAML, merge this into the existing `logger` configuration:

```yaml
logger:
  logs:
    custom_components.haven: debug
```

Version 1.0.13 adds an action trace to the HTTP-attempt records introduced in 1.0.8 and extended in 1.0.12. Example format, with illustrative values:

```text
Haven HTTP attempt: method=POST endpoint=/Commands/SetColor status=200 elapsed=0.250s version=1.0.25 response_bytes=0 trace=012345abcdef
```

Each record represents an actual HTTP transport attempt and includes its method, fixed endpoint-family label, status or transport-failure marker, elapsed time, imported integration version, response byte count, and trace. Timing excludes waiting for serialization or pacing. The byte count measures the decoded response body. The log shows `response_bytes=unavailable` when the integration deliberately skips a 429 or 503 body, receives an incomplete body, or gets no response. These records omit credentials, tokens, headers, body contents, target IDs, and query values. A locally rejected cooldown call produces no HTTP-attempt record. A transport failure does not establish that the request reached Haven. `trace=-` means the request occurred outside a traced entity action or poll, such as initial authentication.

The integration rejects access tokens containing whitespace, control characters or non-ASCII text before using them. For request failures, it reports the endpoint family and HTTP status or exception type. It omits the underlying Requests message and traceback, which can contain authorization headers or full URLs.

The same opt-in DEBUG setting also enables these records:

| Record | Meaning |
| --- | --- |
| `Haven action: phase=service_received` / `service_finished` | Boundary of HA's service wrapper, including its semaphore wait. HA 2024.1 single-entity calls bypass this hook. Finished includes errors or cancellation; only `accepted` identifies an acknowledged batch. |
| `Haven action: phase=received` | Entity-level requested mode, Kelvin/RGB/brightness/named color, mapped command list, running HA and integration versions, and anonymous context/parent links. Named aliases use `mode=color_preset`; old `effect: off` uses `mode=legacy_color_reset`. |
| `Haven action: phase=started` | Coordinator execution begins; `queue_wait` measures only the wait since entity-level receipt, not an earlier HA semaphore wait. |
| `Haven action: phase=accepted` / `error` | Before/after cached state, elapsed time, and `source=optimistic`; errors include HTTP status when available and whether cooldown blocked HTTP locally. |
| `Haven poll` / `Haven poll state` | A separate trace links the summary GET (or legacy inventory GETs) to their reported state, including mode, preset ID, Kelvin, and `color_preset`, with `source=inventory`. Only native patterns populate the diagnostic `effect` field. |
| `Haven color configuration` | The entity's configured supported modes and white presets, explicitly labeled `capability_source=inherited_presets`. |

Action traces propagate into executor work, linking SetColor and On to the same action. Target, context, and parent references use a random process-local keyed hash; the new records contain no raw account, entity, device, context, or user IDs. A boolean records whether a user context exists. These links can help compare manual actions and automation chains, but do not by themselves identify a particular automation or prove a loop. They change after restart. Existing Home Assistant/framework messages and other integrations may contain identifying information; review the complete log before sharing it.

After updating and restarting Home Assistant, enable debug logging and look for `version=1.0.25` in a new HTTP-attempt record. This value comes from the imported client code, rather than rereading the downloaded manifest during each request. A successful command with `response_bytes=0` has an empty acknowledgment; a parsing error with a nonzero count needs further investigation without assuming that the body was empty.

### Manual color and temperature check

1. Redownload the update, fully restart Home Assistant, and verify a new request log says `version=1.0.25`. Record the actual Home Assistant version and Haven device/controller model.
2. Enable debug logging. For this check, start with the light on so a default brightness profile does not change the command sequence. Use **Color preset → Fire** and expect `set_color(12)` followed by `turn_on`. Then use **White temperature → 2700 K** and expect `set_color(1)` followed by `turn_on`. Check the physical light for both changes and compare Home Assistant's active preset/mode after reconciliation.
3. Select **4400 K** and **5000 K** separately and expect IDs 6 and 8. Change only brightness and verify temperature mode is preserved. With the existing temperature slider or a service action, try **3200 K** and expect **3000 K**.
4. Make a short series of rapid temperature changes, ending on **2700 K**. Stop interacting and let outstanding actions and a successful inventory refresh finish. Note whether the marker moves during command completion or only after the poll. This release still executes intermediate selections.
5. Change only brightness while Fire is selected and confirm that the preset remains Fire. Test an ordinary Off action separately. If existing automations use legacy `effect:` inputs, test Fire followed by `effect: "off"`, then Fire → Deep Blue → `effect: "off"`. Expect 2700 K in the first case and Deep Blue in the second.
6. Change the light in the Haven app, then allow a successful HA inventory refresh. Confirm that the external change appears without new command POSTs generated by the refresh.
7. Disable debug logging and save the relevant log excerpt, along with the exact action sequence, expected final temperature, observed marker behavior, and whether the physical light matched it. Include service/action/poll traces rather than only the WebSocket error wrapper.

The API defaults are centralized in [`havenlighting/config.py`](custom_components/haven/havenlighting/config.py). Both remain on the inherited `https://stg-api.havenlighting.com/api` host. The client reuses a Requests session with a **five-second connection timeout** and **thirty-second read-inactivity timeout**; these are not a total wall-clock deadline. The cooldown storage file contains a hashed account key and budget metadata, without passwords or access tokens. Account credentials are managed separately by the Home Assistant configuration entry.

For an unresolved problem, [open an issue](https://github.com/pinskig/hass-haven-lighting-part3/issues) with the integration and Home Assistant versions, the action that failed, and relevant sanitized logs.

## AI-assisted development since the fork

Geoffrey Pinski's work on this fork has used **ChatGPT and Codex** for code analysis, implementation, review, regression tests, and documentation. The merged early pull requests link to their Codex tasks. This section records the post-fork development history through 1.0.25, including earlier approaches that later releases replaced.

The upstream **1.0.5** baseline already supplied zone/group controls, brightness and color mappings, named-color commands through HA's effect argument, token renewal, HACS installation, the 2025 API rewrite, staging endpoints, and session device-ID generation. Those are credited to the original and Redux projects. Part 3's changes are detailed below. Dates use **America/New_York** time; versions 1.0.6–1.0.13 all landed on October 31 locally, although GitHub's UTC dates cross into November 1.

Earlier releases called Fire, Sunset, and Ocean effects, following the inherited implementation. That classification was incorrect; the historical effect/off changes below describe their old HA interface. Version 1.0.15 distinguishes those static colors from Haven's native patterns.

### April 19, 2026 — Initial polling and rate-limit work

[PR #1](https://github.com/pinskig/hass-haven-lighting-part3/pull/1)

- Stopped entity updates from unconditionally forcing a location refresh.
- Added adaptive polling/error backoff, explicit HTTP 429 handling, rate-limit-header diagnostics, and a user-activity reset for faster follow-up after commands.
- Added state-change tracking and removal of absent targets from the in-memory inventory.

This early polling design was later replaced by the shared coordinator and account gate. Missing targets are now retained as unavailable rather than automatically removed from the registries.

### April 19, 2026 — Part 3 naming and repository metadata

[PR #2](https://github.com/pinskig/hass-haven-lighting-part3/pull/2)

Renamed the project and integration to **Haven Lighting Part 3**. Updated HACS naming, configuration wording, installation links, and manifest documentation/issue URLs to this repository. The API rewrite and device-ID behavior remained inherited from Redux.

### May 3, 2026 — Recovery and backoff refinement

[PR #3](https://github.com/pinskig/hass-haven-lighting-part3/pull/3)

Raised the early error-backoff ceiling from 80 to 300 seconds, classified rate-limit/timeout conditions for diagnostics, tracked consecutive successes, and reduced the interval gradually after recovery. Added logs for interval changes and user-activity resets. These adaptive intervals describe the historical implementation, not the shared coordinator cadence used today.

### May 3, 2026 — First explicit cooldown gate

[PR #5](https://github.com/pinskig/hass-haven-lighting-part3/pull/5)

Added a location-refresh cooldown with 60/300/900-second escalation, numeric `Retry-After` propagation through API errors, success-based recovery, and suppression of repeated rate-limit error messages. This initial protection was limited to ordinary location refreshes and process memory. Full endpoint coverage and complete provider waits arrived in 1.0.6; account sharing and restart persistence arrived in 1.0.7.

### May 3, 2026 — Documentation consolidation

[PR #6](https://github.com/pinskig/hass-haven-lighting-part3/pull/6)

Reorganized the README around features, compatibility, HACS installation, configuration, automation examples, troubleshooting, and credits. Added the original **Maintainer + ChatGPT** update section, now replaced by this complete history.

### October 31, 2026 — Version 1.0.6

[Commit 6112f5c](https://github.com/pinskig/hass-haven-lighting-part3/commit/6112f5c54614f22f5d2b659295d85b05a64a141a)

- Introduced one coordinator per discovered location, 60-second shared polling, overlapping-refresh coalescing, and a five-second command-refresh debounce.
- Serialized HTTP requests and token renewal, added minimum request spacing, and enforced cooldowns across authentication, discovery, polling, and commands. Preserved rate-limit errors during renewal and honored full numeric or HTTP-date `Retry-After` waits.
- Retained clients and their budgets across automatic setup retries, kept cached inventory after failed refreshes, and surfaced rejected commands as errors.
- Added reauthentication, normalized-email duplicate prevention, and flow translations.
- Added **38 offline regression tests** for concurrency, cooldowns, and integration boundaries.

### October 31, 2026 — Version 1.0.7

[Commit 901a31e](https://github.com/pinskig/hass-haven-lighting-part3/commit/901a31eea56a897c788e640277b11e22a1b93e31)

- Shared account budgets across clients and setup/reauthentication flows; persisted cooldown deadlines and escalation across reloads and restarts. Added HTTP 503 `Retry-After` handling without increasing 429 escalation.
- Reused HTTP connections, rejected redirects, kept explicit authentication authoritative over ambient credential lookup, centralized API settings/timeouts, and closed sessions without clearing cooldowns.
- Validated API values before publishing immutable snapshots. Separated account/location/zone/group identities, protected registry ownership, and migrated proven legacy identities while preserving entity/device IDs and customization.
- Retained missing or ambiguous targets, discovered additions and reappearances, corrected RGB/white/effect state reporting, and added explicit effect-off behavior. Unchanged snapshots stopped generating redundant Home Assistant state writes.
- Serialized command batches with polling, preserved confirmed partial successes, and propagated refresh cancellation.
- Left logging configuration to Home Assistant while retaining explicit standalone setup. Declared the Requests dependency, removed generated bytecode/OS metadata, and cleaned up stale HACS ZIP metadata.
- Added a GitHub Actions matrix using actual Home Assistant **2024.1.0** and **2026.10.4** with blocked live network access. Coverage grew to **85 unit tests and 19 framework tests on each Home Assistant version**.

### October 31, 2026 — Version 1.0.8

[Commit 678728d](https://github.com/pinskig/hass-haven-lighting-part3/commit/678728d03194e4bda64752856cf324ba26b61743)

- Made color-, temperature-, and effect-only turn-on actions explicitly request power on despite stale cached state.
- Preserved reported brightness during Fire, Sunset, and Ocean selections, which that release still labeled as effects.
- Added sanitized DEBUG records for actual HTTP attempts, including status and elapsed time, while distinguishing locally blocked calls.
- Added regressions for state divergence, effect brightness, request accounting, timing, and sensitive-data exclusion. Validation reached **91 unit tests and 29 framework tests on each Home Assistant version**.

### October 31, 2026 — Version 1.0.9

[Commit a326096](https://github.com/pinskig/hass-haven-lighting-part3/commit/a326096dc120fbf362862bef18e6238ea3dcb441)

- Stopped automatically retrying a sign-in request rejected with HTTP 400. Existing entries now request reauthentication; setup and reauthentication forms show a specific, neutral sign-in rejection message.
- Kept rate limits, service outages, and transport failures on their existing retry/cooldown paths. HTTP 400 from commands or discovery is not reclassified as a sign-in failure.
- Preserved the existing authentication URL, payload, and headers. This change repairs the retry behavior; it does not establish or resolve Haven's underlying reason for a particular rejected login.
- Added offline transport and real Home Assistant regressions for rejected sign-in, absence of automatic retries, successful recovery of the same entry, and preservation of transient-error handling.

### October 31, 2026 — Version 1.0.10

[Commit d658b94](https://github.com/pinskig/hass-haven-lighting-part3/commit/d658b94ae78c35d047c27ce155aeef885206674d)

- Accepted empty successful replies specifically for light commands. An empty HTTP 200 or 202 acknowledgment no longer causes a JSON-decoding error or prevents a color-only action from sending its subsequent power-on command.
- Kept authentication and inventory response validation, HTTP error handling, cooldowns, and the existing retry policy. Nonempty malformed command replies remain errors; commands are not replayed after a decoding failure.
- Added sanitized JSON-decoding errors that identify the endpoint family and HTTP status without including response bodies, credentials, or target IDs.
- Added transport and real Home Assistant regressions for empty command acknowledgments, color/power sequencing, debounced reconciliation, and malformed-response handling. The screenshot that prompted this fix did not include the live response body; offline reproduction establishes the client bug, not the provider's exact response in that incident.

### October 31, 2026 — Version 1.0.11

[Commit 76c68b7](https://github.com/pinskig/hass-haven-lighting-part3/commit/76c68b79562124b9f734df6da64bef693e2d3e48)

- Updated device-registry iteration for newer Home Assistant versions, removing the mapping deprecation warning while retaining compatibility with the older registry API.
- Preserved the global check for devices owned by another configuration entry. Added real Home Assistant regressions for conflicting controller and zone identities, including preservation of the existing owner's custom name and area.
- Kept pending reconciliation and ordinary polling timers when a failed command leaves the cached state unchanged. Previously, republishing the unchanged snapshot canceled a pending command refresh and restarted the polling interval, which could leave the displayed state stale during repeated failures. Confirmed partial successes are still published.
- Added real Home Assistant regressions for a successful command followed by a malformed command reply, and for preserving provider cooldowns when that scheduled refresh runs. The fix does not replay commands or create an additional refresh timer.

### October 31, 2026 — Version 1.0.12

- Extended refresh preservation to partially successful command batches. A confirmed brightness change followed by a failed color reply is published without canceling an already scheduled refresh or resetting the polling interval.
- Added the imported integration version and response byte count to each HTTP-attempt DEBUG record. Debugging enabled after startup can now distinguish running code from downloaded files and empty replies from nonempty replies, without recording response contents.
- Added a real Home Assistant regression for the partially successful brightness/color sequence, plus a consistency check between the imported version marker and the integration manifest.

### October 31, 2026 — Version 1.0.13

- Applied the useful command-result validation identified while reviewing the updated original projects: an explicit `success: false` now fails the command before publishing a false optimistic success. Empty successful replies remain valid acknowledgments, accepted partial changes remain visible, and failures do not replay commands or send a trailing On.
- Added opt-in, redacted action-to-HTTP traces, service/coordinator timing, requested and mapped values, configured color modes, and before/after state. Inventory reads have separate traces and explicitly identify reported state. Logs distinguish optimistic acknowledgment from physical-state confirmation.
- Fixed the effect-off decision to use execution-time state under the operation lock. Concurrent commands on older HA paths can no longer leave a newly started effect active or replace a newer static color with the white fallback.
- Rechecked RGB-to-white transitions, all eight configured white presets, boundary rounding, brightness-only mode preservation, empty responses, failures, rapid adjustments, and external reconciliation with actual Home Assistant. Added guards for current HA's serialized toggle and brightness-step behavior.
- Reproduced a rapid-adjustment backlog, but withheld a coalescing prototype after it introduced a relative-service ordering regression. The release preserves existing serialization and does not claim the marker problem is fully resolved. It adds the diagnostics needed to separate backlog, preset snapping, and subsequent provider state.
- Updated the README with the investigation limits, upstream decisions, debug fields, and a manual reproduction checklist.

#### Upstream comparison and integration decisions

The comparison examined [Mickey Schwab's Home Assistant integration at `8f5ac1c`](https://github.com/mickeyschwab/haven-hass/tree/8f5ac1c4775ff3f1895c8c7914b40503a9f83082) and [Python client at `39d8f5e`](https://github.com/mickeyschwab/haven-python/tree/39d8f5e8a27cf262a3a68a0f826844288cfc37af), alongside the Redux foundation. The explicit unsuccessful-result check is implemented locally without changing Part 3's public light controls, target identities, stored data, dependency requirements, or supported HA minimum.

The upstream `InformationSummaryWithAllZonesGroup` endpoint is a promising way to reduce inventory reads, but a representative zone/group payload and capability schema are still missing. Switching to it now could lose target type, color, or group membership semantics, so Part 3 retains its validated two-request inventory path. The upstream HTTP transport change is also deferred: this installation's observed requests succeeded with Requests, and there is no demonstrated need to add `curl_cffi`. No continuous-Kelvin endpoint or per-device capability mapping was established by that review. No changes have been submitted to the original repositories.

### November 1, 2026 — Version 1.0.14

- Added a **White temperature** dropdown to each zone/group device. Its eight exact options call the existing light temperature service, select Haven's numeric white preset, preserve brightness, and explicitly turn the target on. It shares the coordinator, polling, credentials, and request budget; existing light entity IDs and automations remain valid.
- Corrected preset ID 6 to **4400 K**, using the maintainer's recovered May 26, 2025 Haven `colorDefinitions` response from the Homey work. The recovered material also confirms Fire as ID 12; that ID remains unchanged. Corrected the affected nearest-preset rounding and reporting.
- Fixed exact RGB white `[255, 255, 255]` selecting Lavender. It now selects the current white preset at execution time, or 2700 K when coming from a nonwhite or unknown preset. Other RGB colors retain the existing approximation; no RGB-to-Kelvin conversion was invented for pale colors.
- Kept selector commands on the light service path to preserve current HA's handling of an in-flight white selection followed by toggle. Added regressions for exact payloads, brightness preservation, failure handling, empty acknowledgments, external changes, discovery, linked entity behavior, and white-selection ordering.
- The November 1 log demonstrates both a command backlog and near-white RGB approximation. It also shows cloud inventory acknowledging Fire/white IDs while the maintainer reported different physical output. This release fixes the confirmed selection issues and supplies an exact white control; physical device behavior remains part of the manual check.

### November 1, 2026 — Version 1.0.15

- Corrected **Fire, Sunset, and Ocean** to static colors using the maintainer's recovered Haven/Homey lookup. Added the separate native pattern names **All Colors (35), Warm Colors (33), and Cool Colors (34)** for inventory reporting. No pattern/rate write API is claimed or enabled.
- Added **Color preset** alongside **White temperature**, using the 20 recovered color names and exact IDs. Both selectors share target/device identity, inventory, request pacing, and the serialized light service. Existing white entity IDs and light automations remain valid.
- Hid the misleading effects dropdown while retaining the old named `effect:` inputs for automation compatibility. Kept their old reset behavior in the explicit `reset_legacy_color` path. A locally unsupported native-pattern reset now rejects the entire batch before any brightness or other command is sent.
- Added verified Fire/Sunset RGB swatches in both mapping directions, corrected static mode reporting, and preserved brightness. Actual HA scene tests capture and restore their exact IDs. Ocean remains selectable by name without an invented swatch; documented and tested an explicit Ocean selector/power scene for its capture limitation.
- Updated redacted diagnostics to identify static `color_preset` values separately from native `effect` names, with allowlisted fields and unchanged credential/token exclusions.
- Retained exact white selection, empty successful acknowledgments, command failure handling, polling reconciliation, and queued relative-service behavior. Regression coverage includes exact payloads, legacy aliases, shared device identity, external changes, failures, native pattern rejection, and scene reproduction on both supported test versions.
- Updated this README with the corrected classification, recovered lookup, compatibility details, known limitations, and manual test sequence.

### December 19, 2026 — Version 1.0.17

- Reduced healthy background polling to five minutes while retaining the one-minute failure retry floor and five-second post-command refresh.
- Delayed fresh requests by at least 15 minutes after HTTP 409, honoring longer provider deadlines without replaying rejected commands or increasing the 429 backoff. A rejected light command instead schedules a fresh read.

### December 19, 2026 — Version 1.0.18

- Applied the 15-minute minimum to HTTP 429 rate limits instead of HTTP 409 conflicts. Longer provider waits still take precedence. A rejected 429 command schedules a fresh read after the cooldown, with no write replay. Active 429 or 503 cooldowns remain persistent; obsolete 409 deadlines are ignored on restore.

### December 20, 2026 — Version 1.0.19

- Rejected unsafe access tokens and removed sensitive transport details from error messages and tracebacks.
- Blocked command replay when token renewal returns a different account. Terminal authentication failures during commands now open the reauthentication prompt without waiting for a poll.
- Kept acknowledged state and the normal reconciliation schedule when a caller cancels an in-flight command. Late replies after unload cannot restart polling.
- Avoided repeated saves of unchanged request budgets while retaining new cooldowns and changes that arrive during a save.
- Extended ownership checks to both preset selectors. A conflict discovered after setup no longer blocks unrelated targets or interrupts working lights.
- Documented and tested how Home Assistant default brightness profiles affect white and named color selections.

### December 20, 2026 — Version 1.0.20

- Added the local Haven cooldown indicator and redacted Home Assistant diagnostics for running version, last successful inventory read, latest categorized error, and next eligible request. These read local state only; no provider traffic, polling, or schedules change.
- Added all 32 verified solid colors in Haven app order, with exact RGB/scene restoration and nearest-swatch mapping for other RGB values. The five legacy color choices and white preset behavior remain available. Native patterns are unchanged and are not enabled for writes.

### December 20, 2026 — Version 1.0.21

- Verify the combined inventory against both legacy lists initially and when typed target IDs change. Compatible locations use one steady-state request; unsupported or incompatible summaries retain legacy inventory without repeat probing. Existing rate-limit and authentication behavior remains intact.
- Report the provider's raw pattern rate for known active native patterns and recognize Christmas, July 4th, and Halloween in inventory. Do not infer rate units or send native pattern commands.

### December 20, 2026 — Version 1.0.22

- During startup and legacy migration, recognize only two-part Haven identifiers. Ignore composite and malformed identifiers without changing them or treating them as Haven devices. Preserve existing canonical controller and light registrations and ownership checks.

### December 20, 2026 — Version 1.0.23

- Added optional solar-aware background polling: five minutes around dusk and through dawn, and up to 15 minutes in full daylight. The option is off by default; command readback, cooldowns and failure retry behavior are unchanged.
- Expose provider-reported controller health in local diagnostics with a timestamp. When using legacy inventory, show counts only as last observed, or unknown if no valid observation was captured. No added requests or write controls.

### Version 1.0.24

- Honor 429 and 503 cooldown headers even if the body is interrupted. Round fractional delays up and ignore malformed numeric values.
- Keep healthy cached lights available during a command cooldown when polling is disabled. Preserve the original error in diagnostics when the integration blocks a later request locally.
- Preserve the previous inventory on explicit failures and avoid extra legacy requests after a verified summary fails.
- Skip redundant Home Assistant state writes for unchanged lights and selectors while still reporting renames and availability changes.
- Omit location and target IDs from coordinator and duplicate-inventory errors.

### Version 1.0.25

- Require consistent location identifiers and exclusive controller ownership before migrating legacy entities.
- Keep controls available after an interrupted automatic status check when polling is disabled. Distinguish network failures from provider rejections in diagnostics.
- Share registry checks between platforms, skip duplicate device renames and use verified location names during initial registration when legacy rows omit them.
- Reject explicit failures during sign-in, token renewal and location discovery. Release the session when disabling an entry that is waiting to retry setup.
- For Python callers, use a separate `HavenClient` for each account. Once a successful inventory removes a target, its old `Light` object rejects commands. Get a fresh reference if the target returns.

## Development tests

Version **1.0.25** was verified locally in all three environments below. [GitHub Actions](https://github.com/pinskig/hass-haven-lighting-part3/actions/workflows/tests.yml) runs the same matrix on pushes and pull requests:

| Suite | Environment | Result |
| --- | --- | --- |
| Client and adapter regressions | Python 3.12 | 165 passed |
| Home Assistant integration | HA 2024.1.0 / Python 3.11 | 203 passed, 3 skipped |
| Home Assistant integration | HA 2026.10.4 / Python 3.14 | 206 passed |

These are controlled offline checks. They exercise actual Home Assistant behavior against fake Haven responses; they do not certify live-provider quotas or physical-light behavior. The declared Home Assistant minimum is 2024.1.0; the framework matrix tests the two exact releases above.

The regression suite covers manual refreshes that overlap a post-command check, late platform registration while a zone is absent, cancellation before dispatch, cancellation during a command or partial batch, unloading during an in-flight request, reauthentication with polling disabled, registry conflicts, and default brightness profiles. Storage tests count calls to Home Assistant’s save API and check that changes arriving during a save remain pending.

The three minimum-version skips cover concurrent single-entity toggle and relative-brightness ordering, including a white selection followed by toggle: HA 2024.1 bypasses its platform semaphore on that path, a pre-existing framework limitation this release does not fix. All three ordering tests run and pass on HA 2026.10.4. All preset, legacy-reset, scene, empty-response, action-diagnostic, and external-reconciliation tests run on both versions. The tests verify final backend state and absence of poll-generated command loops; they do not observe the browser control marker or a physical Haven device.

### Unit and contract tests

Run from the repository root with Python 3.12 or later:

```sh
python -m pip install -r tests/requirements.txt
python -m unittest discover -s tests -v
```

No Haven credentials are needed. Tests cover transport behavior, request concurrency, malformed responses, immutable state, command batching, and registry policy. Adapter and registry contract tests use explicitly labeled doubles. Release changes must keep `havenlighting/version.py` and `manifest.json` in sync; the transport tests check this agreement.

### Real Home Assistant tests

Use separate environments for the two framework versions. For **Home Assistant 2026.10.4**, use Python 3.14.2 or later:

```sh
python -m pip install -r tests/requirements-ha-current.txt
python -m pytest tests/ha -v
```

For **Home Assistant 2024.1.0**, use Python 3.11:

```sh
python -m pip install uv==0.13.5
uv pip install --python python --override tests/requirements-ha-min-overrides.txt -r tests/requirements-ha-min.txt
python -m pytest tests/ha -v
```

The minimum-version fixture package was generated for Home Assistant 2024.1.2. The override deliberately installs **2024.1.0 itself** to test the declared compatibility floor. Framework tests use real registries, setup/unload and reauthentication flows, coordinator scheduling, debouncing, and light service handling. Network sockets and live Requests calls are blocked; only explicit fake Haven responses are allowed. [GitHub Actions](.github/workflows/tests.yml) runs the unit suite and both framework environments.

## Credits

- **Original integration:** [Mickey Schwab (@mickeyschwab)](https://github.com/mickeyschwab), [haven-hass](https://github.com/mickeyschwab/haven-hass).
- **Haven Lighting Redux and 2025 API rewrite:** [Stephen Crescenti (@screscenti)](https://github.com/screscenti), [hass-haven-lighting-redux](https://github.com/screscenti/hass-haven-lighting-redux).
- **Haven Lighting Part 3 maintenance and post-fork changes:** [Geoffrey Pinski (@pinskig)](https://github.com/pinskig), with **ChatGPT and Codex** assistance for analysis, implementation, review, testing, and documentation.
