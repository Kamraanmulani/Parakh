import coreWebVitals from "eslint-config-next/core-web-vitals";
import typescript from "eslint-config-next/typescript";

const config = [
  { ignores: [".next*/**", "public/worklets/**", "generated/**", "next-env.d.ts", "test-results/**"] },
  ...coreWebVitals,
  ...typescript,
];

export default config;
