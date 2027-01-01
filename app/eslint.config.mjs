import coreWebVitals from 'eslint-config-next/core-web-vitals';

const config = [
  ...coreWebVitals,
  {
    // New in eslint-plugin-react-hooks 7; existing components predate them. Raise to error once fixed.
    rules: {
      'react-hooks/immutability': 'warn',
      'react-hooks/set-state-in-effect': 'warn',
    },
  },
  { ignores: ['.build/**'] },
];

export default config;
