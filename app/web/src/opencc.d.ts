declare module 'opencc-js/t2cn' {
  export function Converter(options: { from: 'tw' | 'twp' | 'hk' | 't', to: 'cn' }): (text: string) => string
}
