/**
 * 小程序文件上传适配。
 * Taro.uploadFile 走 multipart；文件名通过 formData 传给后端。
 */

import Taro from '@tarojs/taro'
import type { Upload } from './api'

// 只接受从小程序选择器得到的临时文件路径。
export const uploadDocumentFile: Upload = options => {
  if (options.file.kind !== 'weapp') throw new Error('请重新选择微信文件。')
  return Taro.uploadFile({ url: options.url, filePath: options.file.path, name: 'file',
    formData: { file_name: options.file.name }, header: options.header, timeout: options.timeout })
}
