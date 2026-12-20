// Expo's Metro config detects the pnpm workspace automatically (SDK 52+), so
// `@fireplan/api-client` (workspace:*) resolves without watchFolders/nodeModulesPaths tweaks.
const { getDefaultConfig } = require("expo/metro-config");
const { withNativeWind } = require("nativewind/metro");

const config = getDefaultConfig(__dirname);

module.exports = withNativeWind(config, { input: "./src/global.css" });
