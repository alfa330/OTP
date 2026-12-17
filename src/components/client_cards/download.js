/* Скачать файл, который сервер отдал blob'ом (выгрузки «Запросов КЦ»), — в том же окне.
   Имя — из Content-Disposition (настоящее, в filename*=UTF-8''…), иначе запасное. */
export const saveBlobResponse = (response, fallbackName) => {
    const disposition = String(response?.headers?.['content-disposition'] || '');
    const match = /filename\*=UTF-8''([^;]+)/i.exec(disposition) || /filename="?([^";]+)"?/i.exec(disposition);
    const name = match ? decodeURIComponent(match[1]) : fallbackName;
    const url = URL.createObjectURL(response.data);
    const link = document.createElement('a');
    link.href = url;
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    return name;
};
