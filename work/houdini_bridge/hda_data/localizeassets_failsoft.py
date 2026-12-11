import hou
import husd.outputprocessor as base
import os
import shutil
import glob

class LocalizeAssetsOutputProcessor(base.OutputProcessor):
    theParameters = None
    theSubdirectoryParmName = 'localizeassets_subdirectory'

    def __init__(self):
        super(LocalizeAssetsOutputProcessor, self).__init__()
        self.subdirectory = '/'
        self.copiedfiles = {}
        self.destfiles = set()
        self.udimtoken = '<UDIM>'

    @staticmethod
    def hidden():
        return False

    @staticmethod
    def name():
        return 'localizeassets'

    @staticmethod
    def displayName():
        return 'Copy All Assets to Referencing Layer Directory'

    @staticmethod
    def parameters():
        if not LocalizeAssetsOutputProcessor.theParameters:
            parameters = hou.ParmTemplateGroup()
            directoryparm = hou.StringParmTemplate(
                LocalizeAssetsOutputProcessor.theSubdirectoryParmName,
                'Output Subdirectory', 1)
            parameters.append(directoryparm)
            LocalizeAssetsOutputProcessor.theParameters = \
                parameters.asDialogScript()
        return LocalizeAssetsOutputProcessor.theParameters

    def beginSave(self, config_node,
                  config_overrides,
                  lop_node,
                  t,
                  stage_variables):
        super(LocalizeAssetsOutputProcessor, self).beginSave(
            config_node, config_overrides, lop_node, t, stage_variables)
        # Get the extension from the output file parameter.
        subdirectory = self.evalConfig(
            self.theSubdirectoryParmName, config_node, config_overrides, t)
        if subdirectory:
            self.subdirectory = subdirectory

    def processReferencePath(self, asset_path,
            referencing_layer_path,
            asset_is_layer):

        # We don't want to touch other USD files. This only works on assets
        # like texture maps.
        if asset_is_layer:
            return asset_path
        # Leave "opdef", "oplib", and "$HFS" paths alone.
        if asset_path.startswith('opdef:') or asset_path.startswith('oplib:') or \
                asset_path.startswith(hou.text.expandString('$HFS')):
            return asset_path
        # This doesn't work recursively, so skip over any USD layer files.
        # leave them where they are otherwise contained relative references
        # would stop working.
        for ext in ['.usd', '.usda', '.usdc', '.usdz', '.usdnc']:
            if asset_path.endswith(ext):
                return asset_path

        # Figure out the destination for the localization.
        (layer_dir, layer_file) = os.path.split(referencing_layer_path)
        (asset_dir, asset_file) = os.path.split(asset_path)
        # If the asset is already in the same directory or a subdirectory
        # of the layer file, there is no reason to copy it. Also, if the
        # asset file doesn't exist, there's no point trying to copy it, so
        # there is no point updating the asset path.
        asset_exists = os.path.exists(asset_path)
        udim_asset_paths = []
        has_udim_token = False
        
        if self.udimtoken in asset_path:
            udim_asset_paths = glob.glob(asset_path.replace(self.udimtoken, 
                                                            '[1-9]'+'[0-9]'*3))
            asset_exists = True if udim_asset_paths else False
            has_udim_token = True

        if asset_dir.startswith(layer_dir) or not asset_exists:
            new_dir = asset_dir
            new_path = asset_path
            make_unique_path = False
        else:
            new_dir = os.path.join(layer_dir, self.subdirectory)
            new_path = os.path.join(new_dir, asset_file)
            make_unique_path = True
        
        # Check if we've already copied this file to this location.
        copy_key = (asset_path, new_dir)
        if copy_key in self.copiedfiles:
            return self.copiedfiles[copy_key]

        # Check if the destination path has already been created for a
        # different asset path. If it has, increment the file name until we
        # have a unique destination path. Insert an underscore to avoid
        # the automatic number colliding with other numbers in the file name,
        # such as with UDIM tokens. Here are some before/after examples:
        #
        #    reflection.pic --> reflection_2.pic
        #    foobar_<UDIM>.pic --> foobar_<UDIM>_2.pic
        #    diffuse.<UDIM>.pic --> diffuse_2.<UDIM>.pic
        #    foobar_<UDIM>_diffuse.pic --> foobar_<UDIM>_diffuse_2.pic
        #
        
        if make_unique_path:
            while new_path.upper() in self.destfiles:
                extpos = asset_file.find('.')
                if extpos >= 0:
                    asset_file = hou.text.incrementNumberedString(
                        asset_file[0:extpos]+'_') + asset_file[extpos:]
                else:
                    asset_file = hou.text.incrementNumberedString(asset_file)
                new_path = os.path.join(new_dir, asset_file)

            self.destfiles.add(new_path.upper())

        self.copiedfiles[copy_key] = new_path

        # If the new path is different from the asset path, copy the file
        # from the original location to the new location.
        if asset_path != new_path:
            if not os.path.exists(new_dir):
                os.makedirs(new_dir)

            # XPORT fail-soft (12.11.2026): один нечитаемый/битый файл
            # (например, CRC-кластер на диске) НЕ должен аварийно прерывать
            # всю упаковку ассета — тайл остаётся по абсолютному пути,
            # проблема фиксируется в лог; паблиш продолжает собираться.
            if has_udim_token:
                for udim_path in udim_asset_paths:
                    (udim_dir, udim_file) = os.path.split(udim_path)
                    new_udim_path = os.path.join(new_dir, udim_file)
                    udim_exists = os.path.exists(udim_path)
                    try:
                        shutil.copy2(udim_path, new_udim_path)
                    except OSError as e:
                        _xport_log_fail(udim_path, e)
            else:
                try:
                    shutil.copy2(asset_path, new_path)
                except OSError as e:
                    _xport_log_fail(asset_path, e)

        return new_path

################################################################################
# In order to be considered for output processing, this python module
# implements the function that returns a processor object.
#
def _xport_log_fail(path, exc):
    """XPORT fail-soft: журнал нелокализованных файлов (без модалов —
    модал в hrpyc-прогоне вешает оператор)."""
    import time as _t
    try:
        log = os.path.expanduser('~/xport_localize_failures.log')
        with open(log, 'a', encoding='utf-8') as f:
            f.write('%s | %s | %s\n' % (
                _t.strftime('%Y-%m-%d %H:%M:%S'), path, exc))
    except Exception:
        pass


def usdOutputProcessor():
    return LocalizeAssetsOutputProcessor


