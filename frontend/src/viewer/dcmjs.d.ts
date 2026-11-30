// dcmjs ships no typings; only what segExport.ts uses.
declare module "dcmjs" {
  type Dataset = Record<string, unknown>;
  const dcmjs: {
    data: {
      DicomMetaDictionary: {
        naturalizeDataset(json: Record<string, unknown>): Dataset;
        denaturalizeDataset(dataset: Dataset): Record<string, unknown>;
      };
      DicomMessage: {
        readFile(buffer: ArrayBuffer): { dict: Record<string, unknown> };
      };
      datasetToDict(dataset: Dataset): { write(): ArrayBuffer };
    };
  };
  export default dcmjs;
}
