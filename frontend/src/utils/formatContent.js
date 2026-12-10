const VIETNAMESE = /[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]/i;

export const formatAIContent = (content) => {
  if (!content) return "";

  return content
    // 1. Chống lỗi double backslash từ JSON trước
    .replace(/\\\\/g, "\\")
    // 2. Wrap các ký tự tiếng Việt trong Math Mode bằng \text{} 
    
    .replace(/\$([^$]+)\$/g, (match, p1) => {
      if (p1.includes("\\text")) return match;
      // Wrap only the Vietnamese words, so commands such as \times keep working
      const wrapped = p1.replace(/(\\[a-zA-Z]+)|(\p{L}+(?: +\p{L}+)*)/gu, (part, command, words) =>
        !command && VIETNAMESE.test(words) ? `\\text{${words}}` : part
      );
      return `$${wrapped}$`;
    })
    // 3. Chuyển đổi các dạng ngoặc của AI về chuẩn $ và $$
    .replace(/\\\(|\\\)/g, "$")
    .replace(/\\\[|\\\]/g, "$$")
    // 4. Chỉ thêm xuống dòng cho văn bản thường, tránh làm hỏng cấu trúc Math
    .split('\n').map(line => {
      
      if (line.includes('$')) return line;
      return line + "  ";
    }).join('\n');
};