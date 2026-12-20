import { Platform } from "react-native";

/** react-native-web's fade can leave a translucent ghost behind while closing; skip it on web. */
export const MODAL_ANIMATION = Platform.OS === "web" ? "none" : "fade";
