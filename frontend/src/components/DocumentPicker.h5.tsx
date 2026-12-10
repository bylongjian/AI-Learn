/**
 * H5 文件选择器。
 * 隐藏原生 input，用按钮触发；选择后清空 value，保证同一文件可以再次选择。
 */

import { useRef } from 'react'
import { Btn } from './common'
import type { DocumentPickerProps } from './DocumentPicker'

// onError 在 H5 下用不到：浏览器选择器本身不会返回可展示的错误。
export default function DocumentPicker({ disabled, onSelect }: DocumentPickerProps) {
  const input = useRef<HTMLInputElement>(null)
  return <>
    <input ref={input} type='file' accept='.pdf,.docx,.md,.txt' aria-label='选择学习文档' hidden onChange={event => {
      const file = event.target.files?.[0]
      if (file) onSelect({ kind: 'h5', name: file.name, size: file.size, file })
      event.target.value = ''
    }} />
    <Btn disabled={disabled} onClick={() => input.current?.click()}>选择文档上传</Btn>
  </>
}
