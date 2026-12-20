import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  // We sync a tiny bit of auth state from localStorage on mount (empty deps, no loop).
  // Terminal-style UI intentionally renders literal "//" labels in JSX text.
  {
    rules: {
      "react-hooks/set-state-in-effect": "off",
      "react/jsx-no-comment-textnodes": "off",
    },
  },
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
    // Generated protobuf/Connect code (buf generate)
    "app/**/gen/**",
  ]),
]);

export default eslintConfig;
