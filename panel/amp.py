"""Talks to AMP (CubeCoders) to read and change each server's in-game admin list.

The list is AMP's "Admins" setting (game.admins in serverconfig.json). AMP writes
serverconfig.json itself when the server starts, so changing the file directly
would be undone; the change has to go through AMP and needs a restart to apply.
"""
import asyncio
import json
import re
import secrets
import time
import uuid

import aiohttp

MAX_ADMINS = 20
TIMEOUT = aiohttp.ClientTimeout(total=15)
# Most Server manager pages look the instance up before doing anything with it, so the
# list is kept this long rather than logging in to AMP for it each time.
INSTANCES_SECONDS = 10
# A login is used again for this long instead of logging in for every call. AMP can end one
# sooner; it's then logged in again and the call asked again.
SESSION_SECONDS = 300
HEADERS = {"Accept": "application/json", "Content-Type": "application/json", "User-Agent": "OYB-Control"}


class AmpError(Exception):
    pass


class AmpSessionError(AmpError):
    """AMP turned the login away before doing anything, so asking again after logging in is safe."""


def parse_ids(value) -> list[str]:
    """AMP keeps the list as text: "id","id" (the format its own settings page asks for)."""
    if isinstance(value, list):
        items = value
    else:
        text = str(value or "").strip()
        quoted = re.findall(r'"([^"]*)"', text)
        items = quoted if quoted else re.split(r"[\s,]+", text)
    seen = []
    for item in items:
        item = str(item).strip().lower()
        if item and item not in seen:
            seen.append(item)
    return seen


def app_node(node, known):
    """Meta.GenericModule.$MaxUsers -> the App.MaxUsers node AMP actually lists, if it lists one."""
    field = node.rsplit(".", 1)[-1]
    if not field.startswith("$"):
        return node
    found = [k for k in known if k.lower().endswith(".app." + field[1:].lower())]
    return found[0] if len(found) == 1 else node


def format_ids(ids) -> str:
    return ",".join(f'"{i}"' for i in ids)


def instance_name(log_dir: str) -> str:
    """AMP keeps each server under /home/amp/.ampdata/instances/<name>/..., logs included."""
    parts = [p for p in str(log_dir).split("/") if p]
    if "instances" in parts and parts.index("instances") + 1 < len(parts):
        return parts[parts.index("instances") + 1]
    return ""


GAME_NODE = "Meta.GenericModule."
# AMP's own login answers that need a person, not a retry (its AuthenticationResult numbers).
LOGIN_PROBLEMS = {
    5: "The panel's AMP account isn't allowed into this server. Give it access to the instance in AMP.",
    6: "AMP says this server is suspended.",
    20: "AMP wants the panel's AMP account to change its password. Log in to AMP as it once and change it.",
    25: "The panel's AMP account is disabled in AMP.",
    40: "The panel's AMP account has two-factor login on. Use an AMP account without it for the panel.",
    45: "AMP wants the panel's AMP account to set up two-factor login. Use an AMP account without it for the panel.",
    500: "AMP's login server didn't answer. Try again in a minute.",
}


class Amp:
    def __init__(self, url: str, username: str, password: str):
        self.url = url.rstrip("/")
        self.username = username
        self.password = password
        self.nodes = {}
        self._instances = (0.0, None)
        self._sessions = {}

    async def _post(self, http, base, endpoint, args):
        try:
            async with http.post(f"{base}/API/{endpoint}", data=json.dumps(args), headers=HEADERS) as response:
                if response.status in (401, 403):
                    raise AmpSessionError("AMP refused the login. Check the AMP username and password the panel uses.")
                if response.status >= 400:
                    raise AmpError(f"AMP answered {response.status} to {endpoint}.")
                text = await response.text()
        except aiohttp.ClientError as exc:
            raise AmpError(f"Couldn't reach AMP at {self.url}: {exc}") from None
        except TimeoutError:
            raise AmpError(f"AMP at {self.url} didn't answer in time.") from None
        try:
            data = json.loads(text) if text.strip() else None
        except ValueError:
            raise AmpError(f"AMP sent something that isn't JSON for {endpoint}.") from None
        if isinstance(data, dict) and "StackTrace" in data:
            said = f"{data.get('Title', '')} {data.get('Message', '')}".lower()
            if "unauthori" in said or "session" in said:
                raise AmpSessionError(f"AMP turned the login away on {endpoint}: {data.get('Message') or data['Title']}")
            raise AmpError(f"AMP error on {endpoint}: {data.get('Message') or data.get('Title') or 'unknown'}")
        if isinstance(data, dict) and set(data) == {"result"}:
            data = data["result"]
        return data

    async def _login(self, http, base, fresh=False):
        kept = self._sessions.get(base)
        if kept and not fresh and time.monotonic() - kept[0] < SESSION_SECONDS:
            return kept[1]
        result = await self._post(http, base, "Core/Login", {"username": self.username, "password": self.password,
                                                              "token": "", "rememberMe": False})
        if not isinstance(result, dict) or not result.get("success") or not result.get("sessionID"):
            code = result.get("result") if isinstance(result, dict) else None
            if code in LOGIN_PROBLEMS:
                raise AmpError(LOGIN_PROBLEMS[code])
            reason = result.get("resultReason") if isinstance(result, dict) else ""
            raise AmpError(f"AMP refused the login{': ' + str(reason) if reason else ''}. "
                           "Check the AMP username and password the panel uses.")
        self._sessions[base] = (time.monotonic(), result["sessionID"])
        return result["sessionID"]

    async def _call(self, http, base, session, endpoint, args=None):
        kept = self._sessions.get(base)
        session = kept[1] if kept else session
        try:
            return await self._post(http, base, endpoint, {**(args or {}), "SESSIONID": session})
        except AmpSessionError:
            self._sessions.pop(base, None)
            session = await self._login(http, base, fresh=True)
            return await self._post(http, base, endpoint, {**(args or {}), "SESSIONID": session})

    async def instances(self) -> dict:
        """Every instance AMP manages, by its instance name (the folder name under instances/)."""
        at, found = self._instances
        if found is not None and time.monotonic() - at < INSTANCES_SECONDS:
            return dict(found)
        async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
            session = await self._login(http, self.url)
            targets = await self._call(http, self.url, session, "ADSModule/GetInstances", {"ForceIncludeSelf": False})
        found = {}
        for target in targets if isinstance(targets, list) else []:
            for inst in target.get("AvailableInstances") or []:
                if inst.get("InstanceName") and inst.get("Module") != "ADS":
                    found[inst["InstanceName"]] = inst
        self._instances = (time.monotonic(), found)
        return dict(found)

    def forget_instances(self):
        """After a change to the instances themselves, the next look reads them fresh."""
        self._instances = (0.0, None)

    async def _ads(self, endpoint, args=None):
        async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
            session = await self._login(http, self.url)
            return await self._call(http, self.url, session, endpoint, args)

    async def create_instance(self, name, friendly, port, provision):
        """A new instance on this box's ADS, the way AMP's own Create Instance does it.
        AMP picks the game ports itself and downloads the game afterwards."""
        self.forget_instances()
        targets = await self._ads("ADSModule/GetInstances", {"ForceIncludeSelf": True})
        target = next((t.get("InstanceId") for t in targets if isinstance(t, dict) and t.get("InstanceId")), None) \
            if isinstance(targets, list) else None
        if not target:
            raise AmpError("AMP didn't say which machine to create the server on.")
        result = await self._ads("ADSModule/CreateInstance", {
            "TargetADSInstance": target, "NewInstanceId": str(uuid.uuid4()), "Module": "GenericModule",
            "InstanceName": name, "FriendlyName": friendly, "IPBinding": "0.0.0.0", "PortNumber": port,
            "AdminUsername": "admin", "AdminPassword": secrets.token_urlsafe(24), "ProvisionSettings": provision,
            "AutoConfigure": True, "PostCreate": 1, "StartOnBoot": True, "DisplayImageSource": "", "TargetDatastore": -1})
        if isinstance(result, dict) and result.get("Status") is False:
            raise AmpError(f"AMP didn't create {name}: {result.get('Reason') or 'no reason given'}")

    async def delete_instance(self, name, wait=180, pause=3):
        """AMP deletes in the background and answers with that task, so this waits until
        the instance is really off its list."""
        self.forget_instances()
        result = await self._ads("ADSModule/DeleteInstance", {"InstanceName": name})
        if isinstance(result, dict) and (result.get("Status") is False or result.get("State") == 3):
            raise AmpError(f"AMP didn't delete {name}: {result.get('Reason') or result.get('StateMessage') or 'no reason given'}")
        for _ in range(max(1, int(wait / max(pause, 0.01)))):
            self.forget_instances()
            if name not in await self.instances():
                return
            await asyncio.sleep(pause)
        raise AmpError(f"AMP took the delete but {name} is still listed after {wait // 60} minutes. Check AMP.")

    async def ask(self, inst, endpoint, args=None):
        """One call to one instance's own API, logged in fresh."""
        async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
            base, session = await self._instance(http, inst)
            return await self._call(http, base, session, endpoint, args)

    async def status(self, inst) -> dict:
        found = await self.ask(inst, "Core/GetStatus")
        return found if isinstance(found, dict) else {}

    async def settings_spec(self, inst) -> dict:
        """Every setting AMP shows for this instance, by category."""
        found = await self.ask(inst, "Core/GetSettingsSpec")
        return found if isinstance(found, dict) else {}

    async def configs(self, inst, nodes) -> list[dict]:
        """Each setting by node, read in one login; ones AMP doesn't know are left out."""
        async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
            base, session = await self._instance(http, inst)
            replies = await asyncio.gather(*(self._call(http, base, session, "Core/GetConfig", {"node": node})
                                             for node in nodes), return_exceptions=True)
        return [{**setting, "Node": setting.get("Node") or node} for node, setting in zip(nodes, replies)
                if isinstance(setting, dict) and setting.get("Name")]

    async def set_configs(self, inst, values):
        """Several settings ({node: value}) in one login; the nodes AMP refused, by reason.
        The template's $ fields ($MaxUsers and the ports) are AMP's own App settings, so
        they're found by name in AMP's settings list instead."""
        refused = {}
        async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
            base, session = await self._instance(http, inst)
            if any("$" in node for node in values):
                spec = await self._call(http, base, session, "Core/GetSettingsSpec")
                known = [s["Node"] for group in (spec.values() if isinstance(spec, dict) else []) for s in group or []
                         if isinstance(s, dict) and s.get("Node")]
                values = {app_node(node, known): value for node, value in values.items()}
            for node, value in values.items():
                try:
                    result = await self._call(http, base, session, "Core/SetConfig", {"node": node, "value": value})
                except AmpError as exc:
                    refused[node] = str(exc)
                    continue
                if isinstance(result, dict) and result.get("Status") is False:
                    refused[node] = result.get("Reason") or "refused"
        return refused

    async def set_config(self, inst, node, value):
        result = await self.ask(inst, "Core/SetConfig", {"node": node, "value": value})
        if isinstance(result, dict) and result.get("Status") is False:
            raise AmpError(f"AMP didn't save {node}: {result.get('Reason') or 'no reason given'}")

    async def send_console(self, inst, message):
        await self.ask(inst, "Core/SendConsoleMessage", {"message": message})

    async def instance_power(self, name, action):
        """Start or stop a whole AMP instance (its manager, not just the game) through ADS."""
        endpoint = {"start": "ADSModule/StartInstance", "stop": "ADSModule/StopInstance"}[action]
        self.forget_instances()
        async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
            session = await self._login(http, self.url)
            result = await self._call(http, self.url, session, endpoint, {"InstanceName": name})
        if isinstance(result, dict) and result.get("Status") is False:
            raise AmpError(f"AMP didn't {action} {name}: {result.get('Reason') or 'no reason given'}")

    async def _instance(self, http, inst, fresh=False):
        """A logged-in way to reach one instance: through ADS first, straight to its own port if that fails.
        fresh logs in even with a login kept, to find out whether the instance's AMP answers at all."""
        routes = [f"{self.url}/API/ADSModule/Servers/{inst['InstanceID']}"]
        if inst.get("Port"):
            scheme = "https" if inst.get("IsHTTPS") else "http"
            routes.append(f"{scheme}://{inst.get('IP') or '127.0.0.1'}:{inst['Port']}")
        problem = None
        for base in routes:
            try:
                return base, await self._login(http, base, fresh)
            except AmpError as exc:
                problem = exc
        raise problem

    async def _admins_node(self, http, base, session, inst):
        node = self.nodes.get(inst["InstanceID"])
        if node:
            return node
        spec = await self._call(http, base, session, "Core/GetSettingsSpec")
        settings = [s for group in (spec.values() if isinstance(spec, dict) else []) for s in group or []
                    if isinstance(s, dict) and s.get("Node")]
        matches = [s["Node"] for s in settings if s["Node"].lower().split(".")[-1] == "admins"] or \
                  [s["Node"] for s in settings if str(s.get("Name", "")).strip().lower() == "admins"] or \
                  await self._named_node(http, base, session, "admins")
        if len(matches) != 1:
            raise AmpError(f"Couldn't find the Admins setting in AMP for {inst.get('FriendlyName') or inst['InstanceName']}.")
        self.nodes[inst["InstanceID"]] = matches[0]
        return matches[0]

    async def _named_node(self, http, base, session, key):
        """AMP leaves most of a game's own settings out of its settings list, but
        answers for them by name, as Meta.GenericModule.<field>."""
        node = f"{GAME_NODE}{key}"
        found = await self._call(http, base, session, "Core/GetConfig", {"node": node})
        return [node] if isinstance(found, dict) and found.get("Name") else []

    async def _setting_node(self, http, base, session, inst, key):
        cached = self.nodes.get((inst["InstanceID"], key))
        if cached:
            return cached
        spec = await self._call(http, base, session, "Core/GetSettingsSpec")
        settings = [s for group in (spec.values() if isinstance(spec, dict) else []) for s in group or []
                    if isinstance(s, dict) and s.get("Node")]
        matches = [s["Node"] for s in settings if s["Node"].lower().split(".")[-1] == key.lower()] or \
                  await self._named_node(http, base, session, key)
        if len(matches) != 1:
            raise AmpError(f"Couldn't find the {key} setting in AMP for {inst.get('FriendlyName') or inst['InstanceName']}.")
        self.nodes[(inst["InstanceID"], key)] = matches[0]
        return matches[0]

    async def setting(self, inst, key) -> str:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
            base, session = await self._instance(http, inst)
            node = await self._setting_node(http, base, session, inst, key)
            found = await self._call(http, base, session, "Core/GetConfig", {"node": node})
        return str(found.get("CurrentValue") or "") if isinstance(found, dict) else ""

    async def change_setting(self, inst, key, change):
        """Reads the value fresh, runs change() on it and writes the result back,
        so an edit made in AMP in the meantime isn't lost."""
        async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
            base, session = await self._instance(http, inst)
            node = await self._setting_node(http, base, session, inst, key)
            found = await self._call(http, base, session, "Core/GetConfig", {"node": node})
            value = change(str(found.get("CurrentValue") or "") if isinstance(found, dict) else "")
            result = await self._call(http, base, session, "Core/SetConfig", {"node": node, "value": value})
            if isinstance(result, dict) and result.get("Status") is False:
                raise AmpError(f"AMP didn't save it: {result.get('Reason') or 'no reason given'}")
        return value

    async def admins(self, inst) -> list[str]:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
            base, session = await self._instance(http, inst)
            node = await self._admins_node(http, base, session, inst)
            setting = await self._call(http, base, session, "Core/GetConfig", {"node": node})
        return parse_ids(setting.get("CurrentValue") if isinstance(setting, dict) else "")

    async def change_admins(self, inst, add=(), remove=()) -> list[str]:
        """Reads the list fresh, applies the change and writes it back, so edits made in AMP aren't lost."""
        async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
            base, session = await self._instance(http, inst)
            node = await self._admins_node(http, base, session, inst)
            setting = await self._call(http, base, session, "Core/GetConfig", {"node": node})
            ids = parse_ids(setting.get("CurrentValue") if isinstance(setting, dict) else "")
            ids = [i for i in ids if i not in remove] + [i for i in add if i not in ids]
            if len(ids) > MAX_ADMINS:
                raise AmpError(f"Reforger allows up to {MAX_ADMINS} admins per server.")
            result = await self._call(http, base, session, "Core/SetConfig", {"node": node, "value": format_ids(ids)})
            if isinstance(result, dict) and result.get("Status") is False:
                raise AmpError(f"AMP didn't save it: {result.get('Reason') or 'no reason given'}")
            check = await self._call(http, base, session, "Core/GetConfig", {"node": node})
            saved = parse_ids(check.get("CurrentValue") if isinstance(check, dict) else "")
            if saved != ids:
                raise AmpError("AMP took the change but reads back something different. Check the Admins setting in AMP.")
            return saved

    async def restart(self, inst):
        await self.power(inst, "restart")

    async def power(self, inst, action, wait=90, pause=3, step=None):
        """Start, stop, restart or update the game server in one instance. Starting
        one whose AMP is off switches that AMP on first and waits for it to answer."""
        endpoint = {"start": "Core/Start", "stop": "Core/Stop", "restart": "Core/Restart",
                    "update": "Core/UpdateApplication"}[action]
        self.forget_instances()
        async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
            try:
                base, session = await self._instance(http, inst, fresh=True)
            except AmpError:
                if action != "start" or inst.get("Running"):
                    raise
                if step:
                    step("Switching its AMP on first")
                await self.instance_power(inst["InstanceName"], "start")
                for _ in range(max(1, int(wait / max(pause, 0.01)))):
                    await asyncio.sleep(pause)
                    try:
                        base, session = await self._instance(http, inst, fresh=True)
                        break
                    except AmpError:
                        continue
                else:
                    raise AmpError(f"{inst['InstanceName']}'s AMP was switched on but didn't answer within "
                                   f"{wait} seconds. Try Start again in a minute.") from None
            result = await self._call(http, base, session, endpoint)
        if isinstance(result, dict) and result.get("Status") is False:
            raise AmpError(f"AMP didn't {action} it: {result.get('Reason') or 'no reason given'}")
