import { Link } from "expo-router";
import { Text, View } from "react-native";

export default function NotFoundScreen() {
  return (
    <View className="flex-1 items-center justify-center gap-3 bg-slate-50 p-6">
      <Text className="text-xl font-semibold text-slate-900">Page not found</Text>
      <Link href="/" className="text-base font-medium text-brand-700">
        Go to the dashboard
      </Link>
    </View>
  );
}
