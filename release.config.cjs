const createConfig = require("@nicxe/semantic-release-config");
const sharedOptions = {
  componentDir: "custom_components/krisinformation",
  manifestPath: "custom_components/krisinformation/manifest.json",
  projectName: "Krisinformation",
  repoSlug: "Nicxe/krisinformation",
  notifyIssues: false,
};
const config = createConfig(sharedOptions);
const notes = "@semantic-release/release-notes-generator";
const index = config.plugins.findIndex(([name]) => name === notes);
config.plugins[index] = ["./.github/scripts/release-notes.cjs", {
  repo: sharedOptions.repoSlug,
  // Exclusive boundary for the compact format across beta and stable releases.
  since: "b524381fb6c02a1699989fd32287df75d8362f2e",
  locales: { "the integration": "custom_components/krisinformation/translations" },
  createOptions: compactNotes => createConfig({ ...sharedOptions, compactNotes })
    .plugins.find(([name]) => name === notes)[1]
}];

const plugin = (name) =>
  config.plugins.find((item) => Array.isArray(item) && item[0] === name)?.[1];
const exec = plugin("@semantic-release/exec");
const github = plugin("@semantic-release/github");

if (!exec?.prepareCmd || !github?.draftRelease ||
    !github.assets?.some((asset) => asset.path === "custom_components/krisinformation.zip")) {
  throw new Error("Review the shared release configuration before preparing a draft");
}

// Keep the shared analysis and package only runtime files.
exec.prepareCmd = 'python3 scripts/release_package.py "${nextRelease.version}"';
github.successCommentCondition = false;

module.exports = config;
