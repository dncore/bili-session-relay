/*
	Bilibili Browser - independent PotPlayer WebView2 companion plugin.
	Provides a browsable Bilibili page inside PotPlayer and hands clicked
	video URLs to PotPlayer. It does not parse Bilibili streams; the existing
	MediaPlayParse extension continues to handle playback metadata.
*/

string GetTitle() {
	return "Bilibili Browser";
}

string GetVersion() {
	return "0.1.0";
}

string GetDesc() {
	return "Bilibili browsing panel (home, dynamic, search) using PotPlayer WebView2";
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
	return "https://www.bilibili.com/;https://t.bilibili.com/;https://search.bilibili.com/";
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
