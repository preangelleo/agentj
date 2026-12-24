// What wrangler starts (main in wrangler.toml). workerd accepts only handlers, classes and the like as named exports and refuses the
// text constants worker.ts exports for the tests ("Incorrect type for map entry …"), so only these two names reach it.
export { default, PreviewNonces } from "./worker.ts";
