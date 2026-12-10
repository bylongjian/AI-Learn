/**
 * 小程序文件选择器。
 * 从微信聊天记录选择文件，限定 PDF/DOCX/MD/TXT；用户取消不当作错误。
 */

import Taro from '@tarojs/taro'
import { Btn } from './common'
import type { SelectedFile } from '../domain/knowledge'

export interface DocumentPickerProps { disabled: boolean; onSelect(file: SelectedFile): void; onError(message: string): void }
// chooseMessageFile 的取消也走 reject，需要按 errMsg 区分“取消”和“失败”。
export default function DocumentPicker({ disabled, onSelect, onError }: DocumentPickerProps) {
  async function choose() {
    try {
      const result = await Taro.chooseMessageFile({ count: 1, type: 'file', extension: ['pdf', 'docx', 'md', 'txt'] })
      const file = result.tempFiles[0]
      if (file) onSelect({ kind: 'weapp', name: file.name, size: file.size, path: file.path })
    } catch (failure) {
      const message = (failure as { errMsg?: string }).errMsg || ''
      if (!message.includes('cancel')) onError('文件选择未完成，请重试。')
    }
  }
  return <Btn disabled={disabled} onClick={() => void choose()}>选择文档上传</Btn>
}
