/*
	Bilibili Browser - independent PotPlayer WebView2 companion plugin.
	Opens a local loopback page (home / dynamic / favourites / history /
	related / search) in PotPlayer's list window. Clicking a video there asks
	the local relay to renew the Bilibili session and sync the fresh cookie to
	Bilibili_Config.json before PotPlayer starts playback. It does not parse
	Bilibili streams; the existing MediaPlayParse extension handles playback.

	The local page address and the command that starts its transient service
	come from "Bilibili Browser.json" in this folder (written by
	"relay.cli install-browser"). Without that file the list window keeps the
	previous behaviour and loads the Bilibili site directly.
*/

class BrowserSettings {
	string url;
	string ensureExe;
	string ensureArgs;
}

BrowserSettings ReadSettings() {
	BrowserSettings settings;
	string path = HostGetScriptFolder() + "Bilibili Browser.json";
	uintptr fp = HostFileOpen(path);
	if (fp == 0) {
		return settings;
	}
	int64 len = HostFileLength(fp);
	if (len <= 0 || len > 65536) {
		HostFileClose(fp);
		return settings;
	}
	string raw = HostFileRead(fp, int(len));
	HostFileClose(fp);
	JsonReader reader;
	JsonValue root;
	if (reader.parse(raw, root) && root.isObject()) {
		if (root["url"].isString()) {
			settings.url = root["url"].asString();
		}
		if (root["ensure_exe"].isString()) {
			settings.ensureExe = root["ensure_exe"].asString();
		}
		if (root["ensure_args"].isString()) {
			settings.ensureArgs = root["ensure_args"].asString();
		}
	}
	return settings;
}

bool BrowseServiceUp(const string &in baseUrl) {
	string health = baseUrl;
	if (health.substr(health.length() - 1) != "/") {
		health += "/";
	}
	health += "health";
	string reply = HostUrlGetString(health);
	return reply.find("bili-session-relay-browse") >= 0;
}

// PotPlayer restores the list window at startup from its remembered address
// (CastListNavUrl) without asking this script again, so warm the transient
// local page service up on a background thread when PotPlayer starts.
void WarmStartThread(any@ param) {
	BrowserSettings settings = ReadSettings();
	if (settings.url.empty() || settings.ensureExe.empty()) {
		return;
	}
	if (BrowseServiceUp(settings.url)) {
		return;
	}
	HostExecuteProgram(settings.ensureExe, settings.ensureArgs);
}

void OnInitialize() {
	// Wait briefly so the list window (restored at startup from
	// Positions\CastListNavUrl) already finds the page service listening.
	int tid = HostCreateThread(WarmStartThread);
	HostWaitThread(tid, 2000);
}

string GetTitle() {
	return "Bilibili Browser";
}

string GetVersion() {
	return "0.2.0";
}

string GetDesc() {
	return "Bilibili browsing panel: local feed list with on-demand session renewal";
}

bool PlayitemCheck(const string &in path) {
	return false;
}

bool PlaylistCheck(const string &in path) {
	return false;
}

string PlayitemParse(const string &in path, dictionary &MetaData, array<dictionary> &QualityList) {
	return "";
}

array<dictionary> PlaylistParse(const string &in path) {
	array<dictionary> items;
	return items;
}

string GetBroadcastListUrl() {
	BrowserSettings settings = ReadSettings();
	if (settings.url.empty()) {
		return "https://www.bilibili.com/;https://t.bilibili.com/;https://search.bilibili.com/";
	}
	// The local page service is transient: start it on demand when the list
	// window opens (it exits again after being idle).
	if (!BrowseServiceUp(settings.url) && !settings.ensureExe.empty()) {
		HostExecuteProgram(settings.ensureExe, settings.ensureArgs);
	}
	return settings.url;
}

string GetBroadcastListScript() {
	string path = HostGetScriptFolder() + "Bilibili Browser.js";
	uintptr fp = HostFileOpen(path);
	if (fp == 0) {
		return "";
	}
	int64 len = HostFileLength(fp);
	if (len <= 0 || len > 1048576) {
		HostFileClose(fp);
		return "";
	}
	string content = HostFileRead(fp, int(len));
	HostFileClose(fp);
	return content;
}
