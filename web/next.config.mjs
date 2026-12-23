/** @type {import('next').NextConfig} */
const config = {
  poweredByHeader: false,
  outputFileTracingRoot: import.meta.dirname,
  devIndicators: false,
  async redirects() {
    return [{ source: '/', destination: '/en', permanent: false }];
  },
};
export default config;
