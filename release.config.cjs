const config = require("@nicxe/semantic-release-config")({
  componentDir: "custom_components/krisinformation",
  manifestPath: "custom_components/krisinformation/manifest.json",
  projectName: "Krisinformation",
  repoSlug: "Nicxe/krisinformation",
});

const plugin = (name) =>
  config.plugins.find((item) => Array.isArray(item) && item[0] === name)?.[1];
const exec = plugin("@semantic-release/exec");
const github = plugin("@semantic-release/github");

if (!exec?.prepareCmd || !github?.draftRelease ||
    !github.assets?.some((asset) => asset.path === "custom_components/krisinformation.zip")) {
  throw new Error("Review the shared release configuration before preparing a draft");
}

// Keep the shared analysis, notes and notification hooks. Only package runtime files.
exec.prepareCmd = 'python3 scripts/release_package.py "${nextRelease.version}"';
github.successCommentCondition = false;

module.exports = config;
