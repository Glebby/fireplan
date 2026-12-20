/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./src/**/*.{js,jsx,ts,tsx}"],
  presets: [require("nativewind/preset")],
  // "class", not "media": NativeWind v4 on web throws when <html class> changes under "media".
  // The app is light-only for now; a dark theme would toggle the `dark` class explicitly.
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        // Calm teal brand colour; neutrals come from Tailwind's slate scale.
        brand: {
          50: "#f0fdfa",
          100: "#ccfbf1",
          200: "#99f6e4",
          500: "#14b8a6",
          600: "#0d9488",
          700: "#0f766e",
          800: "#115e59",
          900: "#134e4a",
        },
      },
    },
  },
  plugins: [],
};
