import os
from collections import Counter
from pathlib import Path

from PIL import Image, ImageDraw
import numpy as np
from psd_tools import PSDImage

from nml.grfstrings import NewGRFString, default_lang

import grf
import badge

CC_DEFAULT, CC_SWAPPED = 1, 2

CC_START = 0xC6
CC_COLOURS = (
    (8, 24, 88, 255),
    (12, 36, 104, 255),
    (20, 52, 124, 255),
    (28, 68, 140, 255),
    (40, 92, 164, 255),
    (56, 120, 188, 255),
    (72, 152, 216, 255),
    (100, 172, 224, 255)
)

CC2_START = 0x50
CC2_COLOURS = (
    (8, 52, 0, 255),
    (16, 64, 0, 255),
    (32, 80, 4, 255),
    (48, 96, 4, 255),
    (64, 112, 12, 255),
    (84, 132, 20, 255),
    (104, 148, 28, 255),
    (128, 168, 44, 255),
)


def make_remap_range(colours, remap):
    if len(colours) != 8:
        raise ValueError(f'CC replacement range should contain exactly 8 colours but {len(colours)} were found')
    if len(remap) != 8:
        raise ValueError(f'CC replacement range should contain exactly 8 colours but {len(remap)} were found')
    res = {}
    for (r, g, b, a), k in zip(colours, remap):
        # v = (a << 24) | (b << 16) | (g << 8) | r
        v = (r, g, b)
        res[v] = k
    return res

AUTO_REMAP = {}
AUTO_REMAP.update(make_remap_range(CC_COLOURS, range(CC_START, CC_START + 8)))
AUTO_REMAP.update(make_remap_range(CC2_COLOURS, range(CC2_START, CC2_START + 8)))

AUTO_REMAP_SWAPPED = {}
AUTO_REMAP_SWAPPED.update(make_remap_range(CC2_COLOURS, range(CC_START, CC_START + 8)))
AUTO_REMAP_SWAPPED.update(make_remap_range(CC_COLOURS, range(CC2_START, CC2_START + 8)))

THIS_FILE = grf.PythonFile(__file__)
IMAGE_FILES = {}


def _get_image_file(file):
    f = IMAGE_FILES.get(file)
    if f is None:
        f = IMAGE_FILES[file] = grf.ImageFile('sprites/' + file)
    return f


def read_palette_file(file):
    rgb = np.array(Image.open(file).convert('RGB'))
    h, w, _ = rgb.shape
    res = []
    for i in range(h * 8):
        res.append(tuple(map(int, rgb[i // 8, i % 8])))
    return res


class AutoMaskingFileSprite(grf.FileSprite):
    def __init__(self, file, cc_mode, *args, **kw):
        super().__init__(file, *args, **kw)
        self.cc_mode = cc_mode

    def get_data_layers(self, context):
        w, h, rgb, alpha, mask = super().get_data_layers(context)
        assert mask is None
        timer = context.start_timer()

        mask = np.zeros((h, w), dtype=np.uint8)
        remap = AUTO_REMAP_SWAPPED if self.cc_mode == CC_SWAPPED else AUTO_REMAP
        for k, v in remap.items():
            mask[np.all(np.equal(rgb, k), axis=2)] = v

        timer.count_custom('Generating auto CC masks')

        return w, h, rgb, alpha, mask

    def get_fingerprint(self):
        return dict(
            **super().get_fingerprint(),
            cc_mode=self.cc_mode,
        )


class CCReplacingFileSprite(grf.FileSprite):
    def __init__(self, file, cc_replace, cc2_replace, *args, **kw):
        super().__init__(file, *args, **kw)
        self._image = None
        remap = {}
        if cc_replace:
            remap.update(make_remap_range(CC_COLOURS, cc_replace))
        if cc2_replace:
            remap.update(make_remap_range(CC2_COLOURS, cc2_replace))
        self.remap = remap

    def get_data_layers(self, context):
        w, h, rgb, alpha, mask = super().get_data_layers(context)
        assert mask is None
        timer = context.start_timer()

        rgb = grf.np_make_writable(rgb)
        for k, v in self.remap.items():
            rgb[np.all(np.equal(rgb, k), axis=2)] = v

        timer.count_custom('Processing CC replacement')

        return w, h, rgb, alpha, mask

    def get_fingerprint(self):
        return dict(
            **super().get_fingerprint(),
            remap=tuple(self.remap.items()),
        )


class Livery:
    def __init__(self, template, image, *, mask=None, auto_cc=None, cc_replace=None, cc2_replace=None):
        self.template = template
        self.image = image
        self.mask = mask
        self.auto_cc = auto_cc
        self.cc_replace = cc_replace
        self.cc2_replace = cc2_replace
        has_cc_replace = (cc_replace is not None or cc2_replace is not None)
        if self.auto_cc is not None and has_cc_replace:
            raise ValueError('cc_replace/cc2_replace and auto_cc can''t be used together')
        if self.auto_cc and self.mask is not None:
            raise ValueError('mask and auto_cc can''t be used together')
        if has_cc_replace and self.mask is not None:
            raise ValueError('cc_replace/cc2_replace and mask can''t be used together')

    def _get_sprite_func(self):
        image_obj = _get_image_file(self.image)
        if self.auto_cc is not None:
            return lambda *args, **kw: AutoMaskingFileSprite(image_obj, self.auto_cc, *args, **kw)
        if self.cc_replace or self.cc2_replace:
            return lambda *args, **kw: CCReplacingFileSprite(image_obj, self.cc_replace, self.cc2_replace, *args, **kw)
        mask_obj = None
        if self.mask is not None:
            mask_obj = _get_image_file(self.mask)

        def f(x, y, w, h, *args, **kw):
            sprite = grf.FileSprite(
                image_obj,
                x, y, w, h,
                *args,
                **kw,
            )
            if mask_obj is None:
                return sprite
            return grf.WithMask(
                sprite,
                grf.FileSprite(
                    mask_obj,
                    x, y, w, h,
                ),
                mode=grf.MaskMode.OVERDRAW,
            )

        return f

    def get_sprites(self):
        return self.template(self._get_sprite_func())
    
    def get_r_sprites(self):
        return self.template(self._get_sprite_func())


class LiveryFactory:
    def __init__(self, template):
        self.template = template

    def __call__(self, image, *, mask=None, auto_cc=None, cc_replace=None, cc2_replace=None):
        return Livery(self.template, image, mask=mask, auto_cc=auto_cc, cc_replace=cc_replace, cc2_replace=cc2_replace)


def _make_sprite_func(image_file, mask_file=None):
    mask = None
    if mask_file is not None:
        mask = grf.FileMask(
            _get_image_file(mask_file),
            mode=grf.Mask.Mode.OVERDRAW,
        )
    image = _get_image_file(image_file)
    return lambda *args, **kw: grf.FileSprite(image, *args, **kw, mask=mask)

class LiverySprites():
    def __init__(self, name: str, livery: Livery):
        self.name = name

        self.sprites = (livery.get_sprites(), livery.get_r_sprites())
        

def _make_liveries(liveries, is_articulated=False):
    # Currently unused vox stuff
    # sprites = lib.VoxTrainFile(filename).make_sprites()
    # if DEBUG_DIR is not None:
    #     debug_fname = os.path.join(DEBUG_DIR, os.path.basename(filename)[:-4]) + '.png'
    #     lib.make_debug_sprite_sheet(debug_fname, sprites, scale=5)

    res = []
    for name, p in liveries.items():
        p :dict
        if isinstance(p, dict):
            data = {
                'name': f' ({name})',
                'sprites': list(p['livery_sprites'].values())[0].get_sprites(),
                'livery_sprites': [],
                'intermediate_graphics_chain': p.get('intermediate_graphics_chain')
            }
            data['livery_sprites'].extend(LiverySprites(n, l) for n, l in p['livery_sprites'].items())
        # Old vehicles using the Livery type
        else:
            data = {
                'name': f' ({name})',
                'sprites': p.get_sprites(),
                'livery_sprites': [LiverySprites('sprites', p)],
                'intermediate_graphics_chain': None
            }
        res.append(data)

    return res

# Needed for more complex railtype handling to allow for multiple voltages 

class NewGRF(grf.NewGRF):
    
    def __init__(self, *, grfid, name, description, version=None, min_compatible_version=None, format_version=8, url=None, strings=None, id_map_file=None, sprite_cache_path='.cache', preferred_blitter=None, fast_sprite_enumeration=False):
        super().__init__(grfid=grfid, name=name, description=description, version=version, min_compatible_version=min_compatible_version, format_version=format_version, url=url, strings=strings, id_map_file=id_map_file, sprite_cache_path=sprite_cache_path, preferred_blitter=preferred_blitter, fast_sprite_enumeration=fast_sprite_enumeration)
        self._badge_table = None
    
    def add_railtype(self, *railtype_list):
        if self._railtype_table is None:
            self._railtype_table = {}
        
        if railtype_list and isinstance(railtype_list[0], (tuple, list)):
            railtype_list = railtype_list[0]

        rt_id = len(self._railtype_table)

        if isinstance(railtype_list, (list, tuple)):
            if isinstance(railtype_list[0], tuple):
                rtb = grf.to_bytes(railtype_list[0][0])
            else:
                rtb = grf.to_bytes(railtype_list[0])
            railtypes = []
            for rt in railtype_list:
                if isinstance(rt,tuple):
                    railtypes.append(tuple(map(grf.to_bytes, rt)))
                else:
                    railtypes.append(grf.to_bytes(rt))
                
            self._railtype_table[rtb] = (rt_id, tuple(railtypes))
        else:
            rtb = grf.to_bytes(railtype_list)
            self._railtype_table[rtb] = (rt_id, None)

        return rt_id

    def _generate_railtype_table(self):
        if self._railtype_table is None:
            return []

        res = []

        mods = []
        for i, rtlist in self._railtype_table.values():
            if rtlist is None or len(rtlist) == 1:
                continue

            param = 0x7f - len(mods)
            for j, rt in enumerate(rtlist):
                # [param] = rt
                res.append(grf.ComputeParameters(
                    target=param,
                    operation=0,
                    if_undefined=False,
                    source1=255,
                    source2=255,
                    value=rt if isinstance(rt, bytes) else rt[0],
                ))

                # if rt is defined skip the rest (unless it's the last rt)
                skip = 2 * (len(rtlist) - j - 1) - 1
                if skip > 0:
                    skip = 250
                    if isinstance(rt, tuple):
                        for k, r in enumerate(rt):
                            res.append(grf.If(
                                is_static=True,
                                variable=0,
                                condition=0xe,
                                value=r,
                                skip=skip,
                            ))
                            if k == 0:
                                res.append(grf.If(
                                    is_static=True,
                                    variable=self.get_parameter_id('fallback-mode'),
                                    varsize=1,
                                    condition=0x02, # same as
                                    value=0,
                                    skip=len(rt) - 1,
                                ))
                    else:
                        res.append(grf.If(
                            is_static=True,
                            variable=0,
                            condition=0xe,
                            value=rt,
                            skip=skip,
                        ))
                        if rt == b'SAAd' or b'SAAa':
                            res.append(grf.If(
                                is_static=True,
                                variable=self.get_parameter_id('fallback-mode'),
                                varsize=1,
                                condition=0x02,
                                value=2,
                                skip=1,
                            ))
            res.append(grf.Label(250))

            mods.append({'num': param, 'size': 4, 'offset': 8 + i * 4})

        if mods:
            res.append(grf.ModifySprites(mods))

        res.append(grf.DefineMultiple(
            feature=grf.GLOBAL_VAR,
            first_id=0,
            count=len(self._railtype_table),
            props={
                'railtype_table': list(self._railtype_table.keys())
            }
        ))
        return res

    def _encode_string(self, value):
        if isinstance(value, str):
            return grf.to_bytes(value) + bytes([0x00])

    def add_badge(self, badge):
        if self._badge_table is None:
            self._badge_table = {}

        b_id = len(self._badge_table)

        bb = self._encode_string(badge)
        self._badge_table[bb] = b_id

        return b_id

    def set_badge_table(self, badge_list):
        self._badge_table = {}
        for i, b in enumerate(badge_list):
            self._badge_table[self._encode_string(b)] = i
        return tuple(range(len(badge_list)))

    def get_badge_id(self, badge):
        if self._badge_table is None:
            self._badge_table = {}
        
        res = self._badge_table.get(self._encode_string(badge))
        if res is None:
            res = self.add_badge(badge)
        return res
    
    def generate_sprites(self):
        
        res = []

        if self._badge_table is not None:
            res.append(grf.DefineMultiple(
                feature=grf.GLOBAL_VAR,
                first_id=0,
                count=len(self._badge_table),
                props={
                    'badge_table': list(self._badge_table.keys())
                }
            ))

        return super().generate_sprites() + res

class Train(grf.Train):
    def __init__(self, *, liveries, purchase_sprite_towed_id=None, visual_effect=None, mid_stats=None, end_stats=None, track_type=None, loading_speed=None, **kw):
        liveries = _make_liveries(liveries)
        if visual_effect != None:
            if visual_effect[1] >= 24:
                raise Exception("Train visual effect may not be outside the train")
        self.visual_effect = visual_effect
            
        self.mid_stats = mid_stats
        self.end_stats = end_stats
        if kw['length'] <= 8 and (mid_stats or end_stats) != None:
            raise Exception('length must (currently) be more than 8 for multi-capacity trains')

        if track_type is not None:
            if isinstance(track_type, (tuple, list)):
                track_type = tuple(track_type)
                if len(track_type) == 1:
                    kw['track_type'] = track_type[0]
                else:
                    kw['track_types'] = track_type
            else:
                kw['track_type'] = track_type
        
        super().__init__(
            liveries=liveries,
            default_cargo_type=grf.DEFAULT_CARGO_FIRST_REFITTABLE,
            **kw
        )

        if self.additional_text.find('Loading speed') != -1:
            print(self.id)

        if loading_speed is not None:
            self._props['loading_speed'] = loading_speed
            self.additional_text = grf.fake_vehicle_info({'Loading speed': str(loading_speed)}) + ('{}' + self.additional_text if self.additional_text != '' or None else '')
        self.purchase_sprite_towed_id = purchase_sprite_towed_id
        
        # Add visual effect to this part if it is specified in the front. We add it to the other parts further down
        mid_shorten, art_shorten, art_liveries = self._calc_length_articulation(
            kw['length'], kw.get('shorten_by'), liveries)
        if visual_effect is not None:
            if visual_effect[1] <= (8 - art_shorten):
                self._props['visual_effect_and_powered'] = self.visual_effect_and_powered(visual_effect[0], position=visual_effect[1], wagon_power=False)
            else :
                self._props['visual_effect_and_powered'] = self.visual_effect_and_powered(self.VisualEffect.DISABLE, wagon_power=False)

    def _gen_livery_callback(self, g, callbacks, liveries):
        if len(self.liveries) <= 1:
            return

        callbacks.cargo_subtype_text = grf.Switch(
            ranges={i: g.strings.add(l['name']).get_global_id() for i, l in enumerate(self.liveries)},
            default=0x400,
            code='cargo_subtype',
        )
        
    def _add_auto_articulated_parts(self, id, mid_shorten, mid_liveries, art_shorten, art_liveries, props):
        # TODO move auto-articulated stuff to the generation phase so props can be changed after creation.
        art_props = {'misc_flags': self.Flags.USE_CARGO_MULT}
        flags = self._props.get('misc_flags')
        if flags is not None:
            copy_flags = self.Flags.TILT | self.Flags.MULTIPLE_UNIT | self.Flags.USE_2CC
            art_props['misc_flags'] = art_props['misc_flags'] | (flags & copy_flags)
        extra_flags = self._props.get('extra_flags')
        if extra_flags is not None:
            copy_flags = 0x10
            art_props['extra_flags'] = (extra_flags & copy_flags)
        # Copy power for the right 2cc colour, effective power will be zero anyway.
        for k in ('track_type', 'power'):
            if k in props:
                art_props[k] = props[k]
        # Copy props to articulated parts
        mid_props = {}
        end_props = {}
        for k, v in art_props.items():
            mid_props[k] = v
            end_props[k] = v
        if self.mid_stats is not None:
            # Get callbacks for the mid part
            mid_callbacks = self.mid_stats.get('callbacks')
            # Get cargoes for mid part
            for k, v in self.mid_stats.items():
                if k != 'callbacks':
                    mid_props[k] = v
        else:              
            mid_callbacks = None
        if self.end_stats is not None:
            # Get callbacks for the end part
            end_callbacks = self.end_stats.get('callbacks')
            # Get cargoes for end part
            for k, v in self.end_stats.items():
                if k != 'callbacks':
                    end_props[k] = v
        else:              
            end_callbacks = None     
        # Add visual effect to articulated parts if necessary
        if self.visual_effect is not None:
            if self.visual_effect[1] > (8 - art_shorten): # It is not the first part
                if self.visual_effect[1] > (16 - art_shorten - mid_shorten): # It is in the last part
                    mid_vis = self.visual_effect_and_powered(self.VisualEffect.DISABLE, wagon_power=False)
                    tail_vis = self.visual_effect_and_powered(self.visual_effect[0], position=(self.visual_effect[1] - art_shorten - mid_shorten), wagon_power=False)
                else:
                    mid_vis = self.visual_effect_and_powered(self.visual_effect[0], position=(self.visual_effect[1] + 8 - art_shorten), wagon_power=False)
                    tail_vis = self.visual_effect_and_powered(self.VisualEffect.DISABLE, wagon_power=False)
            else:
                mid_vis = self.visual_effect_and_powered(self.VisualEffect.DISABLE, wagon_power=False)
                tail_vis = self.visual_effect_and_powered(self.VisualEffect.DISABLE, wagon_power=False)
            
            mid_props['visual_effect_and_powered'] = mid_vis
            end_props['visual_effect_and_powered'] = tail_vis
        self._do_add_articulated_part(f'__{id}_aa_mid', mid_shorten, mid_liveries, mid_liveries, mid_props, callbacks=mid_callbacks)
        self._do_add_articulated_part(f'__{id}_aa_tail', art_shorten, art_liveries, mid_liveries, end_props, callbacks=end_callbacks)

    def add_articulated_part(self, liveries=None, mid_stats=None, end_stats=None, **props):
        # add these again so that it doesn't propagate down the train.
        self.mid_stats = mid_stats
        self.end_stats = end_stats
        
        if liveries is not None:
            liveries = _make_liveries(liveries, True)
        if 'misc_flags' in props.keys():
            props['misc_flags'] = props['misc_flags']
        elif self._props.get('misc_flags') != None: # we don't want to add this is the main definition so that it is consistent for length > 8 and < 8
            props['misc_flags'] = self._props.get('misc_flags')
        return super().add_articulated_part(
            liveries=liveries,
            default_cargo_type=grf.DEFAULT_CARGO_FIRST_REFITTABLE,
            **props
        )
        
    def _get_set_count(self, liveries):
        sets = 0
        for l in liveries:
            if l.get('livery_sprites') is None:
                sprites = l.get('sprites')
                if sprites is not None:
                    sets += 1
            else:
                for ls in l['livery_sprites']:
                    sets += len(ls.sprites)
        return sets
    
    def _set_sprites(self, liveries):
        res = [grf.Action1(
            feature=grf.TRAIN,
            set_count=self._get_set_count(liveries),
            sprite_count=8,
        )]
        
        layouts = []

        i = 0
        for l in liveries:
            liv = {}
            if l.get('livery_sprites') is None:
                res.extend(l['sprites'])
                liv['empty'] = grf.GenericSpriteLayout(
                    ent1=(i,),
                    ent2=(i,),
                )
                i += 1
            else:
                for ls in l['livery_sprites']:
                    if len(ls.sprites) != 2:
                        raise ValueError('Too many sets of sprites were passed, should be only 2')
                    spritelayouts = list()
                    for s in ls.sprites:
                        res.extend(s)
                        spritelayouts.append(grf.GenericSpriteLayout(
                            ent1=(i,),
                            ent2=(i,),
                        ))
                        i += 1
                    liv[ls.name] = self._direction_switch(spritelayouts[0], spritelayouts[1])
            layouts.append(liv)
        return layouts, res
    
    def _direction_switch(self, forward, reverse):

        # Spec says scope has to be related but works without so yolo

        return grf.Switch(code='vehicle_is_flipped != train_is_driving_backwards',
                related_scope=False,
                ranges={
                    0: forward,
                    1: reverse,
                },
                default=forward,
                )
        
    def _make_graphics(self, liveries, position):
        assert liveries

        layouts, res = self._set_sprites(liveries)
        
        #deal with mapping liveries to subtypes 
        
        pre_subtype_switches = []
        for i, livery in enumerate(liveries):
            if livery.get('intermediate_graphics_chain') is not None:
                pre_subtype_switches.append(livery['intermediate_graphics_chain'](layouts[i]))
            else:
                if layouts[i].get('sprites'):
                    pre_subtype_switches.append(layouts[i].get('sprites'))
                else:
                    pre_subtype_switches.append(list(layouts[i].values())[0])

        if len(liveries) <= 1:
            return res, pre_subtype_switches[0]

        subtype_code = 'cargo_subtype'
        if position > 0:
            subtype_code=f'''
                TEMP[0x10F]=-{position}
                var(0x61, param=0xF2, shift=0, and=0xFF)
            ''',

        subtype = grf.Switch(
            related_scope=False,
            ranges=dict(enumerate(pre_subtype_switches)),
            default=pre_subtype_switches[0],
            code=subtype_code,
        )
        
        return res, subtype

    def _set_callbacks(self, g):
        res = super()._set_callbacks(g)
        self._gen_livery_callback(g, self.callbacks, self.liveries)
        return res

    @staticmethod
    def sw_capacity_calculaiton(load_limit, g: grf.NewGRF):
        res = grf.Switch(code=f'{int(load_limit)} * 16 / cargo_unit_weight',
            ranges={},
            default=0
        )
        return res

    # class for functions realated to trains with multiple capacities
    class LuggageTrain():

        @staticmethod
        def sw_capacity_calculaiton_lug(load_limit, g: grf.NewGRF):
            res = grf.Switch(code=f'{int(load_limit)} * var(0x7F, param={g.get_parameter_id('luggage-capacity')}, shift=0, and=0xFF) * 16 / cargo_unit_weight',
                ranges={},
                default=0
            )
            return res

        def switch_cargo_capacity(self, load_limit, g):
            res = grf.Switch(code=f'cargo_subtype % 2',
                ranges = {
                    0: self.sw_capacity_calculaiton_lug(load_limit, g)
                },
                default=0,
            )
            return res

        @staticmethod
        def switch_subtype(g: grf.NewGRF):
            res = grf.Switch(code='cargo_subtype',
                ranges = {
                    0: g.strings.add(' (Cargo)').get_global_id(),
                    1: g.strings.add(' (No Cargo)').get_global_id()
                },
                default=0x400,
            )
            return res

    class FlipTrain():

        @staticmethod
        def switch_subtype(g: grf.NewGRF):
            res = grf.Switch(code='cargo_subtype',
                ranges = {
                    0: g.strings.add(' (Not Flipped)').get_global_id(),
                    1: g.strings.add(' (Flipped)').get_global_id()
                },
                default=0x400,
            )
            return res

        @staticmethod
        def switch_subtype_luggage(g: grf.NewGRF):
            res = grf.Switch(code='cargo_subtype',
                ranges = {
                    0: g.strings.add(' (Cargo)').get_global_id(),
                    1: g.strings.add(' (No cargo)').get_global_id(),
                    2: g.strings.add(' (Cargo, flipped)').get_global_id(),
                    3: g.strings.add(' (No cargo, flipped)').get_global_id()
                },
                default=0x400,
            )
            return res

        @staticmethod
        def switch_graphics(layouts):
            return grf.Switch(code='cargo_subtype',
                related_scope=False,
                ranges={
                    0: layouts['sprites'],
                    1: layouts['flip_sprites'],
                },
                default=layouts['sprites'],
            )

        @staticmethod
        def switch_graphics_luggage(layouts):
            return grf.Switch(code='cargo_subtype > 1', ranges={
                0: layouts['sprites'],
                1: layouts['flip_sprites']
            },
            default=layouts['sprites']
            )
        
    Luggage = LuggageTrain()
    Flip = FlipTrain()



# TODO write it better
class PurchaseSprite(grf.SpriteWrapper):

    def __init__(self, xofs, yofs, parts, effects, train, towed, debug_dir):
        self.leading_sprite = train.liveries[0]['sprites'][6]   # get the - view for the default livery
        self.train = train
        self.towed = towed
        self.effects = effects
        self.debug_dir = debug_dir
        failed = False

        def property_image(name, sprites):
            value = getattr(self.train, name)
            if value is None:
                raise RuntimeError(f'No purchase sprite for {self.train.name}(#{self.train.id}): {name} is not specified')

            sprite = sprites.get(value)
            if sprite is None:
                raise RuntimeError(f'No purchase sprite for {self.train.name}(#{self.train.id}): no sprite for {name} "{value}"')

            return sprite
            # im = sprite.get_image()[0]
            # assert im.mode == 'RGBA'
            # return im

        self.parts = []
        sprites = [self.leading_sprite]
        for p in parts:
            dx, dy = p['offset']
            if p['property'] == 'self':
                sprite = self.leading_sprite
                is_train = True
            elif p['property'].startswith('towed'):
                s = p['property']
                if '[' in s:
                    index = int(s[s.find('[') + 1: s.find(']')])
                else:
                    index = 0
                if index >= len(self.towed):
                    continue
                sprite = self.towed[index]
                is_train = True
            else:
                sprite = property_image(p['property'], p['sprites'])
                is_train = False

            if sprite is None:
                failed = True
                break

            self.parts.append((is_train, sprite, dx, dy, p.get('effects')))
            sprites.append(sprite)

        super().__init__(sprites)
        self.w = self.h = None
        self.xofs = xofs
        self.yofs = yofs

    @staticmethod
    def _make_checker_effect(img, start, length):
        if start < 0:
            start = img.size[0] + start
        img = img.crop((0, 0, start + length, img.size[1]))
        npimg = np.array(img)
        for x in range(start, start + length):
            # add start to make sure it's consistent for any start
            npimg[(x + start) % 2::2, x] = (0, 0, 0, 0)
        return Image.fromarray(npimg)

    @staticmethod
    def _make_fade_effect(img, start, length):
        if start < 0:
            start = img.size[0] + start
        img = img.crop((0, 0, start + length, img.size[1]))
        npimg = np.array(img)
        step = 1.0 / (length + 1)
        for x in range(start, start + length):
            opacity = (length + start - x) * step
            npimg[:, x, 3] = npimg[:, x, 3] * opacity
        return Image.fromarray(npimg)

    @staticmethod
    def _make_opaque(img, opacity):
        npimg = np.asarray(img).copy()
        npimg[:, :, 3] = npimg[:, :, 3] * opacity
        return Image.fromarray(npimg)

    @staticmethod
    def apply_effects(img, effects):
        for e, args in (effects or {}).items():
            if e == 'checker':
                img = PurchaseSprite._make_checker_effect(img, *args)
            elif e == 'fade_out':
                img = PurchaseSprite._make_fade_effect(img, *args)
            elif e == 'opacity':
                img = PurchaseSprite._make_opaque(img, args)
            elif e == 'crop_x':
                max_width = args
                img = img.crop((0, 0, max_width, img.size[1]))
            else:
                raise ValueError(f'Unknown effect "{e}"')
        return img

    @staticmethod
    def train_image(sprite):
        img = sprite.make_rgba_image()
        assert img.mode == 'RGBA'
        w, h = img.size
        npimg = np.asarray(img)
        x_has_data = [np.any(npimg[:, x, 3]) for x in range(w)]
        x_first_data = min(i for i, x in enumerate(x_has_data) if x)
        x_last_data = max(i for i, x in enumerate(x_has_data) if x)
        y_has_data = [np.any(npimg[y, :, 3]) for y in range(h)]
        # y_first_data = min(i for i, x in enumerate(y_has_data) if x)
        y_last_data = max(i for i, x in enumerate(y_has_data) if x)
        return img.crop((x_first_data, 0, x_last_data + 1, y_last_data + 1))

    def get_image(self):
        w, h = 0, 0
        part_imgs = []

        for is_train, sprite, dx, dy, effects in self.parts:
            if is_train:
                img = PurchaseSprite.train_image(sprite)
                dy += sprite.yofs
            else:
                img = sprite.get_image()[0]
            w += dx
            part_imgs.append((img, (w, dy)))
            w += img.size[0]
            h = max(h, img.size[1] + dy)

        # FIXME
        # if failed:
        #     print(self.leading_sprite)
        #     return self.leading_sprite.get_image()

        im = Image.new('RGBA', (w, h))
        for img, dst in part_imgs:
            im.paste(img, dst)

        im = PurchaseSprite.apply_effects(im, self.effects)

        max_width = 98 - self.xofs
        if im.size[0] > max_width:
            print(f'Warning: purchase sprite for {self.train.name}(#{self.train.id}) is too wide: {im.size[0]}px (max {max_width})')

        if self.debug_dir:
            fname = os.path.join(self.debug_dir, f'purchase_{self.train.id}.png')
            im.save(fname, 'PNG')

        self.w, self.h = im.size
        return im, grf.BPP_32


def make_purchase_sprites(*, newgrf, xofs, yofs, parts, effects=None, debug_dir=None):
    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)

    train_idx = {}
    for t in newgrf.generators:
        if isinstance(t, Train):
            # print(t.id, t.liveries[0]['sprites'][6].file.path)
            train_idx[t.id] = t.liveries[0]['sprites'][6]
            for apid, _, liveries, _, _ in t._articulated_parts or []:
                train_idx[apid] = liveries[0]['sprites'][6]

    for t in newgrf.generators:
        if not isinstance(t, Train):
            continue
        
        apids = set()
        for apid, _, liveries, _, _ in t._articulated_parts or []:
            apids.add(apid)
        
        new_effects = dict(effects)
        towed_list = t.purchase_sprite_towed_id
        if towed_list is None:
            towed_list = []
        elif not isinstance(towed_list, (list, tuple)):
            towed_list = [towed_list]

        towed_sprites = []
        for towed_id in towed_list:
            towed = train_idx.get(towed_id)
            if towed is None:
                print(f'No purchase sprite for {t.name}(#{t.id}): Towed vehicle with id={towed_id} does not exist')
                failed = True
                break
            if not isinstance(towed, (grf.FileSprite, grf.ImageSprite, CCReplace)):
                print(f'No purchase sprite for {t.name}(#{t.id}): Towed vehicle with id={towed_id} has no usable graphics')
                failed = True
                break
            if effects is not None and towed_id not in apids:
                new_effects['checker'] = [t.length * 4 + 1, new_effects['crop_x'] - t.length * 4 - 1]
            towed_sprites.append(towed)

        try:
            t.purchase_sprite = PurchaseSprite(xofs, yofs, parts, new_effects, t, towed_sprites, debug_dir)
        except RuntimeError as e:
            print(str(e))


def make_debug_sprite_sheet(filename, sprites, scale=1):
    rx, ry = 0, 0

    for s in sprites:
        rx += s.w
        ry = max(ry, s.h)

    im = Image.new('RGBA', (rx + 10 * len(sprites) - 10, ry))
    x = 0
    for s in sprites:
        im.paste(s.get_image()[0], (x, 0))
        x += s.w + 10
    if scale != 1:
        im = im.resize((im.size[0] * scale, im.size[1] * scale), Image.NEAREST)
    im.save(filename)


VOX_SIDE_ZL, VOX_SIDE_ZR, VOX_SIDE_X, VOX_SIDE_Y = 0, 0x100, 0x200, 0x300
VOX_SIDE_Z, VOX_SIDE_XY = 0, 0x100


class VoxTrainFile:

    class PreciseView:
        def __init__(self, x_axis, y_axis, z_axis):
            self.x_axis = x_axis
            self.y_axis = y_axis
            self.z_axis = z_axis
            self.data = None

        def load(self, reader, palette):
            S = 4
            S2 = S * 2
            S4 = S * 4
            XY = 15 #7
            stretched_x = self.x_axis.copy()
            stretched_x[1] *= 1.5
            xx = reader.voxels @ stretched_x
            yy = reader.voxels @ self.y_axis
            zz = reader.voxels @ self.z_axis
            cc = reader.voxels[:, 3]

            xmin, xmax = np.amin(xx), np.amax(xx)
            ymin, ymax = np.amin(yy), np.amax(yy)
            self.w = int(xmax - xmin + 2 + .5) * S2
            self.h = int(ymax - ymin + 2 + .5) * S2
            im = Image.new('RGBA', (self.w, self.h), color=(0, 0, 0, 0))
            draw = ImageDraw.Draw(im)

            def cube(x, y, cx, cy, cz):
                x2 = x + S2
                x4 = x + S4
                y1 = y + S
                y2 = y + S2
                draw.polygon(((x, y1 - 1), (x2 - 2, y), (x2 + 1, y), (x4 - 1, y1 - 1), (x2 + 1, y2 - 2), (x2 - 2, y2 - 2)), fill=cz)
                draw.polygon(((x, y1), (x + 1, y1), (x2 - 1, y2 - 1), (x2 - 1, y2 - 1 + XY), (x2 - 2, y2 - 1 + XY), (x, y1 + XY)), fill=cx)
                draw.polygon(((x4 - 1, y1), (x4 - 2, y1), (x2, y2 - 1), (x2, y2 - 1 + XY), (x2 + 1, y2 - 1 + XY), (x4 - 1, y1 + XY)), fill=cy)


            for i in np.argsort(zz):
                x = int((xx[i] - xmin) * S2 + .5)
                y = int((yy[i] - ymin) * S2 + .5)
                c = cc[i]
                cube(
                    x, y,
                    tuple(palette[c | VOX_SIDE_X]),
                    tuple(palette[c | VOX_SIDE_Y]),
                    tuple(palette[c | VOX_SIDE_Z]),
                )

            origin = int(.5 - xmin) // 8, int(.5 - ymin) // 8
            # im.show()
            return im.resize((self.w // S2 // 8, self.h // S2 // 8), Image.BOX), origin


    class DiagView:
        def __init__(self, x_axis, y_axis, z_axis):
            self.x_axis = x_axis
            self.y_axis = y_axis
            self.z_axis = z_axis
            self.data = None
            self.x_view = (self.y_axis[0] == 0)

        def load(self, reader, palette):
            xx = reader.voxels @ self.x_axis
            yy = reader.voxels @ self.y_axis
            zz = reader.voxels @ self.z_axis
            cc = reader.voxels[:, 3]

            xmin, xmax = np.amin(xx), np.amax(xx)
            ymin, ymax = np.amin(yy), np.amax(yy)
            # print(reader.size)
            # reader.size[2]
            self.w = xmax - xmin + 1
            h0 = self.h = ymax - ymin + 3
            self.w = (self.w + 3) // 4 * 4
            self.h = (self.h + 7) // 4 * 4 + 3
            #ymin += self.h - h0 # - 3 * (not self.x_view)
            ymin -= 2 * (not self.x_view)

            zbuf = np.full((self.h, self.w), -1e100)
            data = np.zeros((self.h, self.w), dtype=np.uint16)

            def set_pixel(x, y, z, c):
                if zbuf[y, x] >= z:
                    return
                zbuf[y, x] = z
                data[y, x] = c

            for x, y, z, c in zip(xx, yy, zz, cc):
                x -= xmin
                y = int(y - ymin + .5)
                set_pixel(x, y, z, c | VOX_SIDE_Z)
                set_pixel(x, y + 1, z, c | VOX_SIDE_XY)
                set_pixel(x, y + 2, z, c | VOX_SIDE_XY)

            data = palette[data]
            im = Image.fromarray(data, mode='RGBA')
            im = im.resize((im.size[0] // 4, im.size[1] // 8), Image.BOX)
            origin = -xmin // 4, int(.5 - ymin) // 8
            return im, origin

    def __init__(self, path, *,
                 xy_colour_func=lambda c: c.darken(20),
                 x_colour_func=lambda c: c.darken(40),
                 y_colour_func=None,
                 z_colour_func=lambda c: c.brighten(10)):
        if isinstance(path, grf.VoxReader):
            self.reader = path
            self.path = None
        else:
            self.path = path
            self.reader = grf.VoxReader(path)

        self.xy_colour_func = xy_colour_func
        self.x_colour_func = x_colour_func
        self.y_colour_func = y_colour_func
        self.z_colour_func = z_colour_func

        self.data = None

    def get_image(self):
        pass

    def _make_palette(self, reader):
        def make_remap(func):
            if func is None:
                return reader.vox_palette
            l = map(func, reader.palette)
            palette = np.array(tuple(x.rgb for x in l))
            palette[palette > 1.] = 1.
            palette = np.rint(palette * 255).astype(np.uint8)
            transparency = reader.vox_palette[:,3]
            transparency.shape = (len(transparency), 1)
            palette = np.concatenate((palette, transparency), axis=1)
            return palette

        REMAP_XY = make_remap(self.xy_colour_func)
        REMAP_X = make_remap(self.x_colour_func)
        REMAP_Y = make_remap(self.y_colour_func)
        REMAP_Z = make_remap(self.z_colour_func)
        palette = np.concatenate((REMAP_Z, REMAP_XY, REMAP_X, REMAP_Y))
        palette[0] = (0, 0, 0, 0)

        return palette.astype(np.uint8)

    def _debug_sprites(self, sprites):
        rx, ry = 0, 0

        for s in sprites:
            rx += s.w
            ry = max(ry, s.h)
        im = Image.new('RGBA', (rx + 10 * len(sprites) - 10, ry))
        x = 0
        for s in sprites:
            im.paste(s.get_image()[0], (x, 0))
            x += s.w + 10
        im = im.resize((im.size[0] * 10, im.size[1] * 10), Image.NEAREST)
        im.show()

    def make_sprites(self):
        self.reader.read()
        palette = self._make_palette(self.reader)

        ROTATE = np.array((
            ( 0, 1, 0, 0),
            (-1, 0, 0, 0),
            ( 0, 0, 1, 0),
            ( 0, 0, 0, 1)
        ), dtype=int)
        x = np.array((1, -1, 0, 0), dtype=float)
        y = np.array((.5, .5, -2, 0), dtype=float)
        z = np.array((1., 1, 2 / 3**.5, 0))

        sprites = []

        def add_sprite(v):
            sprites.append(v.load(self.reader, palette))

        for i in range(4):
            add_sprite(self.PreciseView(x, y, z))
            x = x @ ROTATE
            y = y @ ROTATE
            z = z @ ROTATE

        add_sprite(self.DiagView(
            np.array((1, 0, 0, 0), dtype=int),
            np.array((0, 1, -2, 0), dtype=int),
            np.array((2, 0, 1, 0), dtype=int),
        ))
        add_sprite(self.DiagView(
            np.array((-1, 0, 0, 0), dtype=int),
            np.array((0, 1, -2, 0), dtype=int),
            np.array((-2, 0, 1, 0), dtype=int),
        ))
        add_sprite(self.DiagView(
            np.array((0, -1, 0, 0), dtype=int),
            np.array((1, 0, -2, 0), dtype=int),
            np.array((1, 0, 1, 0), dtype=int),
        ))
        add_sprite(self.DiagView(
            np.array((0, 1, 0, 0), dtype=int),
            np.array((1, 0, -2, 0), dtype=int),
            np.array((1, 0, 1, 0), dtype=int),
        ))

        def make_sprite(i, xofs, yofs):
            im, (ox, oy) = sprites[i]
            # return ImageSprite(im, xofs=ox + xofs, yofs=oy + yofs
            # TODO offset to model center instead of origin
            return grf.ImageSprite(im, xofs=xofs - ox, yofs=yofs - oy)

        # sprites = [sprites[x] for x in (7, 1, 4, 0, 6, 3, 5, 2)]
        res = (
            # 4 / 8 (+ox)
            # make_sprite(7, 1, -14),  # |
            # make_sprite(1, 4, -24),  # /
            # make_sprite(4, 11, 16),  # -
            # make_sprite(0, -1, -10),  # \
            # make_sprite(6, -21, -6),  # |
            # make_sprite(3, -34, -16),  # /
            # make_sprite(5, -41, -16),  # -
            # make_sprite(2, -17, -29),  # \
            make_sprite(7, -25, -9),  # |
            make_sprite(1, -31, 4),  # /
            make_sprite(4, -21, -9),  # -
            make_sprite(0, 11, -6),  # \
            make_sprite(6, 26, -7),  # |
            make_sprite(3, 26, 6),  # /
            make_sprite(5, 20, -9),  # -
            make_sprite(2, -6, 17),  # \
        )
        # self._debug_sprites(res)
        return res


class PSDImageFile(grf.ImageFile):
    _INDEX = {}

    @classmethod
    def get(cls, path):
        spath = str(Path(path).resolve())
        f = cls._INDEX.get(spath)
        if f is None:
            f = cls(path)
            cls._INDEX[spath] = f
        return f

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self._images = None
        self._kw_requested = set()

    @staticmethod
    def _make_kw_key(layers=None):
        if isinstance(layers, str):
            layers = (layers,)
        return tuple(layers or ())

    def prepare(self, **kw):
        self._kw_requested.add(self._make_kw_key(**kw))

    def _load_frame(self, fname):
        img = Image.open(fname)
        if img.mode == 'P':
            return (img, grf.BPP_8)
        elif img.mode == 'RGB':
            return (img, grf.BPP_24)
        if img.mode != 'RGBA':
            img = img.convert('RGBA')
        return (img, grf.BPP_32)

    def load(self):
        if self._images is not None:
            return

        psd = PSDImage.open(self.path)
        self._images = {}
        layers = set(l.name for l in psd)

        for kw in self._kw_requested:
            for l in kw:
                if l not in layers:
                    raise ValueError(f'Unknown layer `{l}` requested.')

            def layer_filter(layer):
                return layer.name in kw
            # Use force=True to force RGBA output even if psd mode is RGB
            img = psd.composite(layer_filter=layer_filter, force=True)
            assert img.mode == 'RGBA'
            self._images[kw] = img

    def get_image(self, **kw):
        self.load()
        key = self._make_kw_key(**kw)
        return self._images[key], grf.BPP_32


class SpriteWrapper(grf.Sprite):
    def __init__(self, sprites, *, name=None):
        self.sprites = sprites
        try:
            f = next(iter(self._iter_sprites()))
        except StopIteration:
            raise ValueError('SpriteWrapper sprites to wrap')

        self.sprite = None
        if len(sprites) == 1:
            self.sprite = next(self._iter_sprites())

        super().__init__(w=f.w, h=f.h, xofs=f.xofs, yofs=f.yofs, zoom=f.zoom, bpp=f.bpp, crop=f.crop)

    def _iter_sprites(self):
        if isinstance(self.sprites, dict):
            i = self.sprites.values()
        else:
            i = self.sprites
        for s in i:
            if s is not None:
                yield s

    def get_image_files(self):
        return ()

    def get_resource_files(self):
        # TODO add wrapped class __file__, possibly traversing mro (do that globally?)
        res = super().get_resource_files() + (THIS_FILE,)
        for s in self._iter_sprites():
            res += s.get_resource_files()
        return res

    def get_fingerprint(self):
        res = {'class': self.__class__.__name__}
        if isinstance(self.sprites, dict):
            sf = {}
            for k, s in self.sprites.items():
                if s is None:
                    sf[k] = None
                else:
                    f = s.get_fingerprint()
                    if f is None:
                        return None
                    sf[k] = f
        else:
            sf = []
            for s in self.sprites:
                if s is None:
                    sf.append(None)
                    continue
                f = s.get_fingerprint()
                if f is None:
                    return None
                sf.append(f)
        res['sprites'] = sf
        return res

    def prepare_files(self):
        for s in self._iter_sprites():
            s.prepare_files()


class CompositeSprite(SpriteWrapper):
    def __init__(self, sprites, **kw):
        if len(sprites) == 0:
            raise ValueError('CompositeSprite requires a non-empty list of sprites to compose')
        if len(set(s.zoom for s in sprites)) > 1:
            sprite_list = ', '.join(f'{s.name}<zoom={s.zoom}>' for s in sprites)
            raise ValueError(f'CompositeSprite requires a list of sprites of same zoom level: {sprite_list}')
        super().__init__(sprites, **kw)

    def get_data_layers(self, context):
        npimg = None
        npalpha = None
        npmask = None
        nw, nh = self.w, self.h
        for s in self.sprites:
            w, h, ni, na, nm = s.get_data_layers(context)
            timer = context.start_timer()

            if nw is None:
                nw = w
            if nh is None:
                nh = h
            if nw != w or nh != h:
                raise RuntimeError(f'CompositeSprite layers have different size: {self.sprites[0].name}({nw}, {nh}) vs {s.name}({w}, {h})')

            if ni is not None:
                if npimg is None or na is None:
                    npimg = ni.copy()
                    if na is not None:
                        npalpha = na.copy()
                    else:
                        npalpha = None
                else:
                    full_mask = (na[:, :] == 255)
                    partial_mask = (na[:, :] > 0) & ~full_mask

                    npimg[full_mask] = ni[full_mask]
                    if npalpha is not None:
                        npalpha[full_mask] = 255

                    if npalpha is None:
                        npalpha_norm_mask = np.full(partial_mask.sum(), 1.0)
                    else:
                        npalpha_norm_mask = npalpha[partial_mask] / 255.0

                    na_norm_mask = na[partial_mask] / 255.0
                    resa = npalpha_norm_mask + na_norm_mask * (1 - npalpha_norm_mask)

                    npimg[partial_mask] = (
                        npimg[partial_mask] * npalpha_norm_mask[..., np.newaxis] +
                        ni[partial_mask] * (na_norm_mask * (1.0 - npalpha_norm_mask))[..., np.newaxis]
                    ) / resa[..., np.newaxis]
                    if npalpha is not None:
                        npalpha[partial_mask] = (resa * 255).astype(np.uint8)

            if nm is not None:
                if npmask is None:
                    npmask = nm.copy()
                else:
                    mask = (nm[:, :] != 0)
                    npmask[mask] = nm[mask]

            timer.count_custom('Layering')

        return w, h, npimg, npalpha, npmask



class AutoMask(SpriteWrapper):
    def __init__(self, sprite, cc_mode):
        self.sprite = sprite
        self.cc_mode = cc_mode
        super().__init__(dict(sprite=sprite))

    def get_data_layers(self, context):
        w, h, rgb, alpha, mask = self.sprite.get_data_layers(context)
        assert mask is None
        timer = context.start_timer()

        mask = np.zeros((h, w), dtype=np.uint8)
        remap = AUTO_REMAP_SWAPPED if self.cc_mode == CC_SWAPPED else AUTO_REMAP
        rgb = grf.np_make_writable(rgb)
        for k, v in remap.items():
            m = np.all(np.equal(rgb, k), axis=2)
            mask[m] = v
            rgb[m] = (grf.DEFAULT_BRIGHTNESS, 0, 0)

        timer.count_custom('Generating auto CC masks')

        return w, h, rgb, alpha, mask

    def get_fingerprint(self):
        return dict(
            **super().get_fingerprint(),
            cc_mode=self.cc_mode,
        )


class CCReplace(SpriteWrapper):
    def __init__(self, sprite, cc_replace, cc2_replace):
        remap = {}
        if cc_replace:
            remap.update(make_remap_range(CC_COLOURS, cc_replace))
        if cc2_replace:
            remap.update(make_remap_range(CC2_COLOURS, cc2_replace))
        self.remap = remap
        super().__init__(dict(sprite=sprite))

    def get_data_layers(self, context):
        w, h, rgb, alpha, mask = self.sprite.get_data_layers(context)
        assert mask is None
        timer = context.start_timer()

        rgb = grf.np_make_writable(rgb)
        for k, v in self.remap.items():
            rgb[np.all(np.equal(rgb, k), axis=2)] = v

        timer.count_custom('Processing CC replacement')

        return w, h, rgb, alpha, mask

    def get_fingerprint(self):
        return dict(
            **super().get_fingerprint(),
            remap=tuple(self.remap.items()),
        )


class PSDLivery:

    class Sprite(SpriteWrapper):
        def __init__(self, *, shading, paint, palette):
            self.palette = palette
            super().__init__(dict(shading=shading, paint=paint))

        def get_data_layers(self, context):
            shading, paint = self.sprites['shading'], self.sprites['paint']

            sw, sh, srgb, salpha, smask = shading.get_data_layers(context)
            pw, ph, prgb, palpha, pmask = paint.get_data_layers(context)

            assert smask is None and pmask is None
            assert palpha is not None

            assert sw == pw and ph == ph
            rgb = srgb.copy()
            # rgb = np.zeros((sh, sw, 3), dtype=np.uint8)
            left_mask = (palpha > 0)
            for k, l in self.palette.items():
                pmask = np.all(np.equal(prgb, k), axis=2) & left_mask
                if not np.any(pmask):
                    continue

                left_mask ^= pmask
                for i, cc in enumerate(CC_COLOURS):
                    smask = np.all(np.equal(srgb[pmask], cc[:3]), axis=1)
                    pcopy = pmask.copy()
                    pcopy[pcopy] = smask
                    rgb[pcopy] = l[i]

            unused_pixels = np.where(left_mask)
            if len(unused_pixels[0]) > 0:
                x, y = unused_pixels[0][0], unused_pixels[1][0]
                raise RuntimeError(f'No-main colour used in paint layer, first pixel at ({x}, {y}) in the croped square: {tuple(prgb[x, y])}')

            return sw, sh, rgb, salpha, None

        def get_fingerprint(self):
            return dict(
                **super().get_fingerprint(),
                palette=tuple(self.palette.items()),
            )


    def __init__(self, paint_palette, path, *, shading=None, paint=None, overlay=None, r_overlay=None, auto_cc=None, cc_replace=None, cc2_replace=None, template=None):
        if template is None:
            raise ValueError('Sprite must use a template')

        if shading is None and overlay is None:
            raise ValueError('Sprite must use shading or overlay')
        self.template = template

        if len(paint_palette) % 8 != 0:
            raise ValueError('Paint palette must have exactly 8 shades for each colour')
        self._paint_palette = {}

        for i, ccp in enumerate((CC_COLOURS, CC2_COLOURS)):
            pal = [c[:3] for c in ccp]
            if pal != paint_palette[i * 8: i * 8 + 8]:
                raise ValueError(f'Row {i} in the paint palette doesn''t match CC colours')
            for c in pal:
                self._paint_palette[c] = pal

        for i in range(16, len(paint_palette), 8):
            main_colour = paint_palette[i + 4]
            if main_colour in self._paint_palette:
                raise ValueError(f'Colour {main_colour} is used as the main colour more than once in the paint palette (row {i})')
            self._paint_palette[main_colour] = paint_palette[i: i + 8]

        self.file = PSDImageFile.get(path)

        mklist = lambda l: l if isinstance(l, (tuple, list)) else (None if l is None else (l,))
        self.shading = mklist(shading)
        self.paint = mklist(paint)
        self.overlay = mklist(overlay)
        self.r_overlay = mklist(r_overlay)

        self.auto_cc = auto_cc
        self.cc_replace = cc_replace
        self.cc2_replace = cc2_replace
        self._has_cc_replace = (cc_replace is not None or cc2_replace is not None)
        if self.auto_cc is not None and self._has_cc_replace:
            raise ValueError('cc_replace/cc2_replace and auto_cc can''t be used together')

    def _get_sprite_func(self, reverse):
        def f(x, y, w, h, *args, **kw):
            def mksprite(layers):
                if layers is None:
                    return None
                return grf.FileSprite(
                    self.file,
                    x, y, w, h,
                    *args,
                    **kw,
                    layers=layers,
                )

            if self.shading is None:
                return mksprite(self.overlay)

            sprite = mksprite(self.shading)

            if self.paint is not None:
                sprite = self.Sprite(
                    shading=sprite,
                    paint=mksprite(self.paint),
                    palette=self._paint_palette,
                )

            if self.overlay is not None and reverse == False:
                sprite = CompositeSprite((sprite, mksprite(self.overlay)))

            if self.r_overlay is not None and reverse == True:
                sprite = CompositeSprite((sprite, mksprite(self.r_overlay)))
            
            if self.auto_cc is not None:
                return AutoMask(sprite, self.auto_cc)

            if self._has_cc_replace:
                return CCReplace(sprite, self.cc_replace, self.cc2_replace)

            return sprite

        return f

    def get_sprites(self):
        return self.template(self._get_sprite_func(False))
    
    def get_r_sprites(self):
        return self.template(self._get_sprite_func(True))
    
class SetPurchaseOrder(grf.SetPurchaseOrder): # we want to have the name of top level contain the lowest level one this is not suported by grf-py nativly.

    def set_variant_callbacks(self, g):
        for _, (x, names) in self._variant_callbacks.items():
            c = x.callbacks.name = grf.Switch(
                code='extra_callback_info1',
                ranges = {
                    0x20 | (level << 8): g.strings.add(name + ' - {SILVER}' + x.name).get_global_id()
                    for level, name in names.items()
                },
                default=0x400,
            )
        self._variant_callbacks_set = True
        return self

class Badges(grf.SpriteGenerator):
    
    def __init__(self, g):
        self.grf = g
        self.classes = dict()
        self.badges = {}
        self.used_badges = set()
    
    def set_train_badges(self, badges):
        res = []
        for c, blist in badges.items():
            self.grf.get_badge_id(c)
            for badge_label in blist:
                if c == 'role':
                    if badge_label not in ('heavy_freight', 'freight', 'light_freight', 'shunting', 'international', 'express_passenger', 'regional_passenger', 'suburban_passenger', 'metro', 'utility', 'very_high_speed', 'mail', 'driving_cab', '1st_class', '2nd_class', '3rd_class'):
                        raise ValueError('Unallowed badge: role/', badge_label)
                assert badge_label != 'restaurant_car'
                self.used_badges.add(f'{c}/{badge_label}')
                res.append(self.grf.get_badge_id(c+'/'+badge_label))
        return res
    
    def find_missing(self, check_sprite=False):
        for k, v in self.classes.items():
            if k == 'flag':
                continue
            if v is None:
                print(f'Badge class {k} is missing a name')
        for b in list(self.used_badges):
            if b.startswith('flag'):
                continue
            if b not in self.badges:
                print(f'Badge: {b} not defined in this grf')
                
    def set_badge_info(self, b, name,  action1, action2):
        self.badges[b] = [name, action1, action2]

    def set_badges_info_text_only(self, badge_class, badge_class_name, badge_info):
        self.set_badge_info(badge_class, badge_class_name, None, None)
        for bl, info in badge_info.items():
            self.set_badge_info(f'{badge_class}/{bl}', info[0], None, None)

    def set_badges_info(self, badge_class, badge_class_name, badge_info):
        action1 = []
        i = 0
        self.set_badge_info(badge_class, badge_class_name, None, None)
        for bl, info in badge_info.items():
            action2 = None
            if info[1] is not None:
                action1.append(info[1])
                action2 = grf.GenericSpriteLayout(ent1=(i,), ent2=(i,))
                i += 1
            self.set_badge_info(f'{badge_class}/{bl}', info[0], badge_class, action2)
        action1.insert(0, grf.Action1(badge.BADGES, i, 1))
        self.classes[badge_class] = action1
        
    def get_sprites(self, g):
        res = []
        used_classes = set()
        for b, v in self.badges.items():
            if not isinstance(v[1], list):
                if v[1] in self.classes:
                    if v[1] in used_classes:
                        res += badge.Badge(b, name=v[0], icon=(None, v[2])).get_sprites(g)
                    else:
                        res += badge.Badge(b, name=v[0], icon=(self.classes[v[1]], v[2])).get_sprites(g)
                        used_classes.add(v[1])
                else:
                    res += badge.Badge(b, name=v[0], icon=(v[1], v[2])).get_sprites(g)
            else:
                res += badge.Badge(b, name=v[0], icon=(v[1], v[2])).get_sprites(g)
        return res